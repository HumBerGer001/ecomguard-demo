const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

const SESSION_KEY = 'ecomguard_session_id';
const APPEAL_STAGES = ['通知解读', '证据提交', '事实核验', '整改方案', '复核报告'];

const state = {
  sessionId: localStorage.getItem(SESSION_KEY) || '',
  profile: null,
  loginRole: 'merchant',
  loginOptions: null,
  categories: [],
  samples: null,
  qaBusy: false,
  listingBusy: false,
  qualId: null,
  qualBusy: false,
  qualDemoDocs: new Set(),
  appealId: null,
  appealBusy: false,
  appealStageIndex: 0,
  appealDone: false,
  appealReview: null,
  appealFiles: [],
  reviewerTab: 'qual',
  reviewerTasks: { qual: [], listing: [], appeal: [] },
  reviewerBusy: false,
  reviewerOverview: null,
  reviewerSignature: null,
  reviewerPendingTotal: null,
  listingReviewId: null,
  qualPipelineId: null,
  qualPipelineCategory: '',
  listingPipelineId: null,
  listingPipelineCategory: '',
  mineTab: 'qualification',
  merchantRecords: null,
  merchantSignature: null,
  merchantStatuses: null,
  pollTimer: null,
  pollBusy: false,
  unifiedBusy: false,
  unifiedInitialized: false,
  unifiedLastResponse: null,
  activePipelineId: null,
  activePipeline: null,
};

const VIEW_META = {
  overview: { crumb: 'EcomGuard / Overview', title: '运行总览' },
  unified: { crumb: 'EcomGuard / Orchestrator / Unified Entry', title: '统一入口' },
  qa: { crumb: 'EcomGuard / Agents / Policy QA', title: '规则问答' },
  listing: { crumb: 'EcomGuard / Agents / Listing Review', title: '拍品审查' },
  qualification: { crumb: 'EcomGuard / Agents / Qualification Audit', title: '资质审核' },
  appeal: { crumb: 'EcomGuard / Agents / Appeal', title: '违规申诉' },
  mine: { crumb: 'EcomGuard / Merchant / Profile', title: '我的' },
  'reviewer-overview': { crumb: 'EcomGuard / Reviewer / Workbench', title: '审核工作台' },
  'reviewer-inbox': { crumb: 'EcomGuard / Reviewer / Tasks', title: '审核任务' },
};

function escapeHtml(value) {
  return String(value ?? '')
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
    .replaceAll("'", '&#39;');
}

function nl2br(value) {
  return escapeHtml(value).replaceAll('\n', '<br />');
}

function formatSize(bytes) {
  const n = Number(bytes || 0);
  if (n >= 1024 * 1024) return `${(n / 1024 / 1024).toFixed(1)} MB`;
  if (n >= 1024) return `${Math.round(n / 1024)} KB`;
  return `${n} B`;
}

function toast(message, type = '') {
  const box = document.createElement('div');
  box.className = `toast ${type}`;
  box.textContent = message;
  $('#toast-container').appendChild(box);
  setTimeout(() => box.remove(), 3600);
}

function setText(id, value) {
  const el = document.getElementById(id);
  if (el) el.textContent = String(value ?? '—');
}

async function api(path, options = {}) {
  const headers = { ...(options.headers || {}) };
  if (state.sessionId) headers['X-Session-Id'] = state.sessionId;
  let body = options.body;
  if (body && !(body instanceof FormData) && typeof body !== 'string') {
    headers['Content-Type'] = 'application/json';
    body = JSON.stringify(body);
  }
  const fetchOptions = { ...options, headers, body };
  delete fetchOptions.skipAuthRedirect;
  const res = await fetch(path, fetchOptions);
  let data = null;
  try { data = await res.json(); } catch (_) { /* ignore */ }
  if (!res.ok) {
    if (res.status === 401 && !options.skipAuthRedirect) {
      handleUnauthorized();
    }
    const detail = data?.detail;
    const err = new Error(typeof detail === 'string' ? detail : `请求失败（${res.status}）`);
    err.status = res.status;
    throw err;
  }
  return data;
}

/* ================= Login / Session ================= */
async function showLogin() {
  $('#app-shell').classList.add('hidden');
  $('#login-screen').classList.remove('hidden');
  await loadLoginOptions();
}

function handleUnauthorized() {
  if (!state.sessionId && !state.profile) return;
  state.sessionId = '';
  state.profile = null;
  localStorage.removeItem(SESSION_KEY);
  toast('登录已失效，请重新登录', 'error');
  showLogin();
}

async function loadLoginOptions() {
  try {
    const data = await api('/api/login/options', { skipAuthRedirect: true });
    state.loginOptions = data.tenants || [];
    const tenantSel = $('#login-tenant');
    tenantSel.innerHTML = state.loginOptions.map((t) => `<option value="${escapeHtml(t.id)}">${escapeHtml(t.id)} · ${escapeHtml(t.name)}</option>`).join('');
    fillLoginMerchants();
  } catch (err) {
    toast(err.message, 'error');
  }
}

function fillLoginMerchants() {
  const tenantId = $('#login-tenant').value;
  const tenant = (state.loginOptions || []).find((t) => t.id === tenantId);
  const merchantSel = $('#login-merchant');
  const merchants = tenant?.merchants || [];
  merchantSel.innerHTML = merchants.map((m) => `<option value="${escapeHtml(m.id)}">${escapeHtml(m.id)} · ${escapeHtml(m.shop_name)}（${escapeHtml(m.name)}）</option>`).join('');
}

function bindLoginEvents() {
  $$('#role-switch .role-card').forEach((card) => {
    card.addEventListener('click', () => {
      state.loginRole = card.dataset.role;
      $$('#role-switch .role-card').forEach((c) => c.classList.toggle('active', c === card));
      $('#merchant-login-fields').classList.toggle('hidden', state.loginRole !== 'merchant');
      $('#reviewer-login-fields').classList.toggle('hidden', state.loginRole !== 'reviewer');
    });
  });
  $('#login-tenant').addEventListener('change', fillLoginMerchants);
  $('#login-submit').addEventListener('click', doLogin);
  $('#login-submit').addEventListener('keydown', (e) => { if (e.key === 'Enter') doLogin(); });
}

async function doLogin() {
  const btn = $('#login-submit');
  if (btn.disabled) return;
  const body = { role: state.loginRole };
  if (state.loginRole === 'merchant') {
    body.tenant_id = $('#login-tenant').value;
    body.merchant_id = $('#login-merchant').value;
    if (!body.tenant_id || !body.merchant_id) { toast('请选择租户与商家店铺', 'error'); return; }
  }
  btn.disabled = true;
  const oldHtml = btn.innerHTML;
  btn.textContent = '登录中...';
  try {
    const data = await api('/api/login', { method: 'POST', body, skipAuthRedirect: true });
    state.sessionId = data.session_id;
    state.profile = data.profile;
    localStorage.setItem(SESSION_KEY, data.session_id);
    await enterApp(data.profile);
  } catch (err) {
    toast(err.message, 'error');
  } finally {
    btn.disabled = false;
    btn.innerHTML = oldHtml;
  }
}

async function logout() {
  try { await api('/api/logout', { method: 'POST', skipAuthRedirect: true }); } catch (_) { /* ignore */ }
  state.sessionId = '';
  state.profile = null;
  localStorage.removeItem(SESSION_KEY);
  resetSessionState();
  await showLogin();
}

function resetSessionState() {
  stopPolling();
  state.samples = null;
  state.categories = [];
  state.qaBusy = false;
  state.listingBusy = false;
  state.qualId = null;
  state.qualBusy = false;
  state.qualDemoDocs = new Set();
  state.appealId = null;
  state.appealBusy = false;
  state.appealStageIndex = 0;
  state.appealDone = false;
  state.appealReview = null;
  state.appealFiles = [];
  state.reviewerTab = 'qual';
  state.reviewerTasks = { qual: [], listing: [], appeal: [] };
  state.reviewerBusy = false;
  state.reviewerOverview = null;
  state.reviewerSignature = null;
  state.reviewerPendingTotal = null;
  state.listingReviewId = null;
  state.qualPipelineId = null;
  state.qualPipelineCategory = '';
  state.listingPipelineId = null;
  state.listingPipelineCategory = '';
  state.mineTab = 'qualification';
  state.merchantRecords = null;
  state.merchantSignature = null;
  state.merchantStatuses = null;
  state.pollBusy = false;
  state.unifiedBusy = false;
  state.unifiedInitialized = false;
  state.unifiedLastResponse = null;
  state.activePipelineId = null;
  state.activePipeline = null;
  resetQaUI();
  resetListingUI();
  resetQualificationUI();
  resetReviewerUI();
  resetMineUI();
  resetUnifiedUI();
}

async function enterApp(profile) {
  state.profile = profile;
  resetSessionState();
  $('#login-screen').classList.add('hidden');
  $('#app-shell').classList.remove('hidden');

  const isReviewer = profile.role === 'reviewer';
  // 用户信息
  const avatar = $('#user-avatar');
  avatar.textContent = isReviewer ? '审' : '商';
  avatar.classList.toggle('reviewer', isReviewer);
  $('#user-name').textContent = profile.display_name || profile.name || '用户';
  $('#user-sub').textContent = isReviewer ? '全平台 · 审核员' : `${profile.tenant_id} · ${profile.merchant_id}`;
  $('#sidebar-role').textContent = isReviewer ? '平台审核员' : '商家';
  $('#sidebar-tenant').textContent = isReviewer ? '全平台' : `${profile.tenant_id}`;

  // 导航权限隔离
  $$('.nav-item').forEach((btn) => {
    const role = btn.dataset.role || 'both';
    const visible = role === 'both' || role === profile.role;
    btn.classList.toggle('hidden', !visible);
    btn.classList.remove('active');
  });
  $$('.nav-label-inner').forEach((el) => el.classList.toggle('hidden', isReviewer));

  // 表单默认值
  if (!isReviewer) {
    $('#qual-merchant').value = profile.merchant_name || '';
  }

  await loadSamples();
  const defaultView = isReviewer ? 'reviewer-overview' : 'overview';
  await showView(defaultView);
  await primePollingBaseline();
  startPolling();
}

/* ================= Navigation ================= */
function showView(view) {
  $$('.nav-item').forEach((btn) => btn.classList.toggle('active', btn.dataset.view === view));
  $$('.view').forEach((el) => el.classList.toggle('active', el.id === `view-${view}`));
  const meta = VIEW_META[view] || VIEW_META.overview;
  $('#crumb').textContent = meta.crumb;
  $('#page-title').textContent = meta.title;
  const main = $('.main');
  if (main) main.scrollTo({ top: 0 });
  if (view === 'overview') loadOverview();
  if (view === 'unified') initUnifiedView();
  if (view === 'qa') loadQaFaq();
  if (view === 'listing') applyListingPipelineContext();
  if (view === 'qualification') { applyQualPipelineContext(); loadMerchantQualifications(); }
  if (view === 'appeal') initAppealView();
  if (view === 'mine') loadMineView();
  if (view === 'reviewer-overview') loadReviewerOverview();
  if (view === 'reviewer-inbox') loadReviewerInbox();
}

function bindNav() {
  $$('.nav-item').forEach((btn) => btn.addEventListener('click', () => showView(btn.dataset.view)));
  $$('[data-goto]').forEach((el) => el.addEventListener('click', () => showView(el.dataset.goto)));
}

/* ================= Charts ================= */
let chartSeq = 0;

function renderRadar(container, items) {
  if (!container) return;
  const data = (items || []).filter((x) => x && x.label !== undefined);
  if (!data.length) { container.innerHTML = '<div class="empty-small">暂无指标</div>'; return; }
  const id = `radar-${++chartSeq}`;
  const W = 440, H = 290, cx = 220, cy = 142, R = 88;
  const n = data.length;
  const angle = (i) => (-Math.PI / 2) + (i * 2 * Math.PI) / n;
  const point = (i, r) => [cx + Math.cos(angle(i)) * r, cy + Math.sin(angle(i)) * r];
  const poly = (r) => data.map((_, i) => point(i, r).map((v) => v.toFixed(1)).join(',')).join(' ');
  const rings = [0.25, 0.5, 0.75, 1].map((f) => `<polygon points="${poly(R * f)}" fill="none" stroke="#e2e8f0" stroke-width="1" />`).join('');
  const axes = data.map((_, i) => {
    const [x, y] = point(i, R);
    return `<line x1="${cx}" y1="${cy}" x2="${x.toFixed(1)}" y2="${y.toFixed(1)}" stroke="#e2e8f0" stroke-width="1" />`;
  }).join('');
  const dataPts = data.map((d, i) => point(i, R * Math.max(0, Math.min(100, Number(d.value) || 0)) / 100));
  const dataPoly = dataPts.map((p) => `${p[0].toFixed(1)},${p[1].toFixed(1)}`).join(' ');
  const dots = dataPts.map((p, i) => {
    const d = data[i];
    return `<circle cx="${p[0].toFixed(1)}" cy="${p[1].toFixed(1)}" r="4" fill="#4f46e5" stroke="#fff" stroke-width="2" />
      <text x="${p[0].toFixed(1)}" y="${(p[1] - 9).toFixed(1)}" text-anchor="middle" font-size="9.5" font-weight="700" fill="#4338ca">${escapeHtml(d.value)}</text>`;
  }).join('');
  const labels = data.map((d, i) => {
    const [x, y] = point(i, R + 25);
    let anchor = 'middle';
    if (x > cx + 8) anchor = 'start';
    else if (x < cx - 8) anchor = 'end';
    const dy = y < cy - 8 ? -2 : y > cy + 8 ? 9 : 3;
    return `<text x="${x.toFixed(1)}" y="${(y + dy).toFixed(1)}" text-anchor="${anchor}" font-size="11.5" font-weight="600" fill="#475569">${escapeHtml(d.label)}</text>`;
  }).join('');
  container.innerHTML = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="合规能力雷达图">
    <defs>
      <linearGradient id="${id}" x1="0" y1="0" x2="0" y2="1">
        <stop offset="0%" stop-color="#6366f1" stop-opacity="0.36"/>
        <stop offset="100%" stop-color="#06b6d4" stop-opacity="0.12"/>
      </linearGradient>
    </defs>
    ${rings}${axes}
    <polygon points="${dataPoly}" fill="url(#${id})" stroke="#4f46e5" stroke-width="2" stroke-linejoin="round" />
    ${dots}${labels}
  </svg>`;
}

function renderTrend(container, items) {
  if (!container) return;
  const data = (items || []).filter((x) => x && x.day !== undefined);
  if (!data.length) { container.innerHTML = '<div class="empty-small">暂无趋势数据</div>'; return; }
  const id = `trend-${++chartSeq}`;
  const W = 480, H = 260, left = 36, right = 18, top = 20, bottom = 34;
  const plotW = W - left - right;
  const plotH = H - top - bottom;
  const rawMax = Math.max(...data.map((d) => Number(d.value) || 0), 10);
  const maxVal = Math.ceil(rawMax / 20) * 20;
  const xAt = (i) => left + (data.length === 1 ? plotW / 2 : (i * plotW) / (data.length - 1));
  const yAt = (v) => top + (1 - Math.max(0, Math.min(maxVal, Number(v) || 0)) / maxVal) * plotH;
  const gridCount = 4;
  let grid = '';
  for (let i = 0; i <= gridCount; i++) {
    const val = (maxVal / gridCount) * i;
    const y = yAt(val);
    grid += `<line x1="${left}" y1="${y.toFixed(1)}" x2="${W - right}" y2="${y.toFixed(1)}" stroke="#eef2f7" stroke-width="1" />
      <text x="${left - 8}" y="${(y + 3).toFixed(1)}" text-anchor="end" font-size="9" fill="#94a3b8">${Math.round(val)}</text>`;
  }
  const pts = data.map((d, i) => [xAt(i), yAt(d.value)]);
  let lineD = `M ${pts[0][0].toFixed(1)} ${pts[0][1].toFixed(1)}`;
  for (let i = 1; i < pts.length; i++) {
    const mx = (pts[i - 1][0] + pts[i][0]) / 2;
    lineD += ` C ${mx.toFixed(1)} ${pts[i - 1][1].toFixed(1)}, ${mx.toFixed(1)} ${pts[i][1].toFixed(1)}, ${pts[i][0].toFixed(1)} ${pts[i][1].toFixed(1)}`;
  }
  const areaD = `${lineD} L ${pts[pts.length - 1][0].toFixed(1)} ${(top + plotH).toFixed(1)} L ${pts[0][0].toFixed(1)} ${(top + plotH).toFixed(1)} Z`;
  const dots = pts.map((p, i) => `<circle cx="${p[0].toFixed(1)}" cy="${p[1].toFixed(1)}" r="4" fill="#fff" stroke="#4f46e5" stroke-width="2.4" />
    <text x="${p[0].toFixed(1)}" y="${(p[1] - 10).toFixed(1)}" text-anchor="middle" font-size="9.5" font-weight="700" fill="#4338ca">${escapeHtml(data[i].value)}</text>`).join('');
  const xLabels = pts.map((p, i) => `<text x="${p[0].toFixed(1)}" y="${H - 10}" text-anchor="middle" font-size="10" fill="#64748b">${escapeHtml(data[i].day)}</text>`).join('');
  container.innerHTML = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="近 7 日审核趋势图">
    <defs>
      <linearGradient id="${id}" x1="0" y1="0" x2="0" y2="1">
        <stop offset="0%" stop-color="#6366f1" stop-opacity="0.28"/>
        <stop offset="100%" stop-color="#6366f1" stop-opacity="0.02"/>
      </linearGradient>
      <linearGradient id="${id}-line" x1="0" y1="0" x2="1" y2="0">
        <stop offset="0%" stop-color="#4f46e5"/>
        <stop offset="100%" stop-color="#06b6d4"/>
      </linearGradient>
    </defs>
    ${grid}
    <path d="${areaD}" fill="url(#${id})" />
    <path d="${lineD}" fill="none" stroke="url(#${id}-line)" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round" />
    ${dots}${xLabels}
  </svg>`;
}

/* ================= Overview ================= */
function applyLlmInfo(data) {
  const ready = !!data.llm_ready;
  $('#llm-pill').classList.toggle('mock', !ready);
  $('#llm-pill-text').textContent = ready ? `${data.llm_model} 已连接` : 'Mock 演示模式';
  $('#sidebar-llm').textContent = ready ? data.llm_model : 'Mock 模式';
  $('#infra-llm').textContent = ready ? data.llm_model : 'Mock 模式';
  if (data.faq_count !== undefined) $('#sidebar-faq').textContent = `${data.faq_count} 条`;
}

async function loadOverview(opts = {}) {
  if (!state.profile || state.profile.role !== 'merchant') return;
  try {
    const data = await api('/api/overview');
    $('#kpi-faq').textContent = data.faq_count;
    const total = (data.listing_reviews || 0) + (data.qualification_reviews || 0) + (data.appeals || 0);
    $('#overview-count').textContent = `审核记录 ${total} 条`;
    applyLlmInfo(data);
    renderRadar($('#merchant-radar'), data.radar);
    renderTrend($('#merchant-trend'), data.trend);
  } catch (err) {
    if (!opts.silent) toast(err.message, 'error');
  }
}

/* ================= Policy QA ================= */
function resetQaUI() {
  const box = $('#qa-messages');
  if (!box) return;
  box.innerHTML = `<div class="msg assistant">
    <div class="msg-avatar indigo">Q</div>
    <div class="msg-body"><div class="msg-bubble">您好，我是平台规则问答助手。您可以问我入驻资质、类目准入、违规处罚、申诉流程等问题。我会优先在 Redis 问答库中精确匹配，未命中时给出通用回答并提示以平台规则为准。</div><div class="msg-meta"><span>规则问答 Agent</span><span>刚刚</span></div></div>
  </div>`;
  const inspectorEmpty = $('#qa-inspector-empty');
  const inspector = $('#qa-inspector');
  if (inspectorEmpty) inspectorEmpty.classList.remove('hidden');
  if (inspector) inspector.classList.add('hidden');
}

function appendQaMessage(role, content, extra = {}) {
  const wrap = document.createElement('div');
  wrap.className = `msg ${role}`;
  const avatar = role === 'user' ? '<div class="msg-avatar user">我</div>' : '<div class="msg-avatar indigo">Q</div>';
  const tags = [];
  if (extra.matched === true) tags.push('<span class="msg-tag green">FAQ 精确命中</span>');
  if (extra.matched === false) tags.push('<span class="msg-tag amber">LLM 通用回答</span>');
  if (extra.mode === 'faq') tags.push('<span class="msg-tag">Redis · 零 LLM 调用</span>');
  const source = extra.source ? `<div class="msg-source">来源：${escapeHtml(extra.source)}</div>` : '';
  const disclaimer = extra.disclaimer ? `<div class="msg-source">${escapeHtml(extra.disclaimer)}</div>` : '';
  const who = role === 'user' ? (state.profile?.role === 'reviewer' ? '审核员' : '商家') : '规则问答 Agent';
  wrap.innerHTML = `${avatar}<div class="msg-body"><div class="msg-bubble">${nl2br(content)}</div>${tags.length ? `<div class="msg-tags">${tags.join('')}</div>` : ''}${source}${disclaimer}<div class="msg-meta"><span>${escapeHtml(who)}</span><span>刚刚</span></div></div>`;
  $('#qa-messages').appendChild(wrap);
  scrollToBottom($('#qa-messages'));
}

function appendTyping(container, avatarClass, letter) {
  const wrap = document.createElement('div');
  wrap.className = 'msg assistant';
  wrap.dataset.typing = '1';
  wrap.innerHTML = `<div class="msg-avatar ${avatarClass}">${letter}</div><div class="msg-body"><div class="msg-bubble"><span class="typing"><i></i><i></i><i></i></span></div></div>`;
  container.appendChild(wrap);
  scrollToBottom(container);
  return wrap;
}

function scrollToBottom(el) {
  if (el) el.scrollTop = el.scrollHeight;
}

async function loadQaFaq() {
  try {
    const data = await api('/api/faq/examples');
    const items = data.items || [];
    const suggest = $('#qa-suggest');
    const mini = $('#qa-faq-list');
    if (suggest && !suggest.dataset.loaded) {
      suggest.innerHTML = items.slice(0, 4).map((q) => `<button class="suggest-chip" data-q="${escapeHtml(q)}">${escapeHtml(q)}</button>`).join('');
      suggest.dataset.loaded = '1';
      suggest.querySelectorAll('.suggest-chip').forEach((b) => b.addEventListener('click', () => sendQa(b.dataset.q)));
    }
    if (mini) {
      mini.innerHTML = items.map((q) => `<button class="faq-mini-item" data-q="${escapeHtml(q)}">${escapeHtml(q)}</button>`).join('');
      mini.querySelectorAll('.faq-mini-item').forEach((b) => b.addEventListener('click', () => { showView('qa'); sendQa(b.dataset.q); }));
    }
  } catch (err) {
    toast(err.message, 'error');
  }
}

async function sendQa(text) {
  const question = (text || '').trim();
  if (!question || state.qaBusy) return;
  state.qaBusy = true;
  const input = $('#qa-input');
  const btn = $('#qa-send');
  input.value = '';
  input.disabled = true;
  btn.disabled = true;
  appendQaMessage('user', question);
  const typing = appendTyping($('#qa-messages'), 'indigo', 'Q');
  try {
    const data = await api('/api/qa/ask', { method: 'POST', body: { question } });
    typing.remove();
    appendQaMessage('assistant', data.answer || '', data);
    updateQaInspector(data);
  } catch (err) {
    typing.remove();
    appendQaMessage('assistant', '抱歉，请求失败：' + err.message, { matched: false });
    toast(err.message, 'error');
  } finally {
    state.qaBusy = false;
    input.disabled = false;
    btn.disabled = false;
    input.focus({ preventScroll: true });
  }
}

function updateQaInspector(data) {
  $('#qa-inspector-empty').classList.add('hidden');
  const box = $('#qa-inspector');
  box.classList.remove('hidden');
  $('#qa-norm').textContent = data.normalized || '—';
  const badge = $('#qa-match-badge');
  badge.textContent = data.matched ? '命中 FAQ' : '未命中';
  badge.className = `tag ${data.matched ? 'green' : 'amber'}`;
  $('#qa-source').textContent = data.source || '—';
  $('#qa-mode').textContent = data.mode === 'faq' ? 'Redis 精确匹配' : 'LLM 通用回答';
  $('#qa-disclaimer').textContent = data.disclaimer || '';
}

/* ================= Listing Review ================= */
function resetListingUI() {
  state.listingReviewId = null;
  state.listingPipelineId = null;
  state.listingPipelineCategory = '';
  const lb = $('#listing-pipeline-banner');
  if (lb) { lb.classList.add('hidden'); lb.innerHTML = ''; }
  const empty = $('#listing-empty');
  const body = $('#listing-result-body');
  if (empty) empty.classList.remove('hidden');
  if (body) { body.classList.add('hidden'); body.innerHTML = ''; }
  const formIds = ['listing-title', 'listing-price', 'listing-desc'];
  formIds.forEach((id) => { const el = document.getElementById(id); if (el) el.value = ''; });
  if ($('#listing-category')) $('#listing-category').value = '';
  $$('#listing-quals input[type="checkbox"]').forEach((cb) => { cb.checked = false; });
}

function populateCategorySelect(selectEl, defaultText = '请选择类目') {
  if (!selectEl) return;
  const current = selectEl.value;
  selectEl.innerHTML = `<option value="">${escapeHtml(defaultText)}</option>` + state.categories.map((c) => `<option value="${escapeHtml(c)}">${escapeHtml(c)}</option>`).join('');
  if (current && state.categories.includes(current)) selectEl.value = current;
}

function renderListingSamples() {
  const box = $('#listing-samples');
  const samples = state.samples?.listing_samples || [];
  box.innerHTML = samples.map((s) => `<button class="sample-btn" data-id="${escapeHtml(s.id)}">${escapeHtml(s.name)}</button>`).join('');
  box.querySelectorAll('.sample-btn').forEach((btn) => btn.addEventListener('click', () => {
    const sample = samples.find((s) => s.id === btn.dataset.id);
    if (!sample) return;
    box.querySelectorAll('.sample-btn').forEach((b) => b.classList.toggle('active', b === btn));
    fillListingForm(sample);
  }));
}

function fillListingForm(sample) {
  $('#listing-title').value = sample.title || '';
  $('#listing-category').value = sample.category || '';
  $('#listing-price').value = sample.price ?? '';
  $('#listing-desc').value = sample.description || '';
  const quals = sample.qualifications || [];
  $$('#listing-quals input[type="checkbox"]').forEach((cb) => { cb.checked = quals.includes(cb.value); });
}

async function submitListing() {
  if (state.listingBusy) return;
  const title = $('#listing-title').value.trim();
  const category = $('#listing-category').value;
  if (!title) { toast('请填写拍品标题', 'error'); return; }
  if (!category) { toast('请选择所属类目', 'error'); return; }
  const payload = {
    title,
    category,
    price: Number($('#listing-price').value || 0),
    description: $('#listing-desc').value.trim(),
    qualifications: $$('#listing-quals input[type="checkbox"]:checked').map((cb) => cb.value),
  };
  if (state.listingPipelineId) payload.pipeline_id = state.listingPipelineId;
  state.listingBusy = true;
  const btn = $('#listing-submit');
  const oldText = btn.innerHTML;
  btn.disabled = true;
  btn.textContent = '智能审查中...';
  try {
    const data = await api('/api/listings/review', { method: 'POST', body: payload });
    state.listingReviewId = data.review_id || null;
    if (data.pipeline) {
      state.activePipelineId = data.pipeline.pipeline_id;
      state.activePipeline = data.pipeline;
      updatePipelineCardInDom(data.pipeline);
      state.listingPipelineId = null;
      state.listingPipelineCategory = '';
      renderListingPipelineBanner();
      toast('Pipeline 第二步已完成：拍品审查已执行', 'success');
    }
    renderListingResult(data);
  } catch (err) {
    toast(err.message, 'error');
  } finally {
    state.listingBusy = false;
    btn.disabled = false;
    btn.innerHTML = oldText;
  }
}

function renderListingResult(data) {
  $('#listing-empty').classList.add('hidden');
  const body = $('#listing-result-body');
  body.classList.remove('hidden');
  const decision = data.decision || 'manual';
  const label = data.decision_label || { pass: '通过', manual: '转人工', reject: '驳回' }[decision] || decision;
  const color = { pass: '#10b981', manual: '#f59e0b', reject: '#f43f5e' }[decision] || '#6366f1';
  const score = Number(data.weighted_score || 0);
  const ringStyle = `background: conic-gradient(${color} ${Math.max(0, Math.min(100, score)) * 3.6}deg, #e2e8f0 0deg);`;
  const dims = (data.dimension_scores || []).map((d) => {
    const s = Math.max(0, Math.min(100, Number(d.score || 0)));
    const cls = s < 60 ? 'low' : s < 85 ? 'mid' : '';
    return `<div class="dim-row"><div class="dim-name">${escapeHtml(d.name)}<small>权重 ${Math.round((d.weight || 0) * 100)}%</small></div><div class="dim-track"><div class="dim-fill ${cls}" style="width:${s}%"></div></div><div class="dim-score">${s}</div></div>`;
  }).join('');
  const issues = (data.issues || []).map((issue) => {
    const p = issue.priority || 'medium';
    const pClass = p === 'high' ? 'red' : p === 'medium' ? 'amber' : 'purple';
    return `<div class="issue-card ${escapeHtml(p)}">
      <div class="issue-head"><span class="tag ${pClass}">${p === 'high' ? '高' : p === 'medium' ? '中' : '低'}风险</span><span class="tag purple">${escapeHtml(issue.dimension || '')}</span><span class="issue-title">${escapeHtml(issue.description || '')}</span></div>
      <div class="issue-meta"><span>定位：${escapeHtml(issue.location || '—')}</span><span>依据：${escapeHtml(issue.rule || '—')}</span></div>
      ${issue.evidence ? `<div class="issue-evidence">证据：${escapeHtml(issue.evidence)}</div>` : ''}
      ${issue.suggestion ? `<div class="issue-suggestion">→ ${escapeHtml(issue.suggestion)}</div>` : ''}
    </div>`;
  }).join('');
  const pendingReviewer = data.review_status === 'pending_reviewer';
  let statusBanner;
  if (data.review_status === 'reviewed') {
    const act = data.reviewer_decision?.action || (data.decision === 'pass' ? 'approve' : 'reject');
    const ok = act === 'approve';
    const comment = data.reviewer_decision?.comment ? ` 审核意见：${data.reviewer_decision.comment}` : '';
    statusBanner = `<div class="review-banner ${ok ? 'approved' : 'rejected'}" style="margin:0 0 16px"><b>${ok ? '✓ 审核员已复核：通过发布' : '× 审核员已复核：驳回拍品'}</b>审核员已完成复核，最终结论以本次复核结果为准。${escapeHtml(comment)}</div>`;
  } else if (pendingReviewer) {
    statusBanner = `<div class="review-banner pending" style="margin:0 0 16px"><b>已进入审核员低分复核队列</b>该拍品得分低于 80 或 AI 结论为转人工/驳回，已持久化并同步至审核员端「低分拍品」待办，由审核员复核后给出最终结论。</div>`;
  } else {
    statusBanner = `<div class="review-banner approved" style="margin:0 0 16px"><b>AI 自动通过</b>该拍品得分 ≥ 80 且未命中人工复核条件，已完成自动审查。</div>`;
  }
  body.innerHTML = `
    <div class="result-inner">
      <div class="result-head">
        <div><h3>拍品审查结果 <span class="mini-tag">${escapeHtml(data.review_id || '')}</span></h3><p>${escapeHtml(data.listing?.category || '')} · ${escapeHtml(data.listing?.title || '')}</p></div>
        <span class="decision-badge ${escapeHtml(decision)}">${escapeHtml(label)}</span>
      </div>
      ${statusBanner}
      <div class="score-row">
        <div class="score-ring" style="${ringStyle}"><div class="score-ring-inner"><b>${score}</b><span>加权总分</span></div></div>
        <div class="score-meta"><h4>六维合规评分</h4><p>${escapeHtml(data.summary || '')}</p><div class="meta-line"><span>模型置信度 ${Math.round((data.confidence || 0) * 100)}%</span><span>发现问题 ${(data.issues || []).length} 项</span><span>类目：${escapeHtml(data.listing?.category || '—')}</span></div></div>
      </div>
      <div class="summary-text">${escapeHtml(data.summary || '')}</div>
      <div class="section-label">六维评分明细</div>
      <div class="dim-list">${dims}</div>
      <div class="section-label">违规清单</div>
      <div class="issue-list">${issues || '<div class="empty-small">未发现违规项，拍品资料符合当前规则要求。</div>'}</div>
    </div>`;
  const resultCard = $('#listing-result');
  if (resultCard) resultCard.scrollTop = 0;
}

/* ================= Qualification Audit ================= */
function resetQualificationUI() {
  state.qualPipelineId = null;
  state.qualPipelineCategory = '';
  const qb = $('#qual-pipeline-banner');
  if (qb) { qb.classList.add('hidden'); qb.innerHTML = ''; }
  const empty = $('#qual-empty');
  const body = $('#qual-result-body');
  if (empty) empty.classList.remove('hidden');
  if (body) { body.classList.add('hidden'); body.innerHTML = ''; }
  $$('#qual-uploads input[type="file"]').forEach((inp) => { inp.value = ''; });
  $$('#qual-uploads .upload-slot').forEach((slot) => slot.classList.remove('has-file'));
  $$('#qual-uploads em[data-file-for]').forEach((em) => { em.textContent = '点击上传'; });
  state.qualDemoDocs = new Set();
  if ($('#qual-category')) $('#qual-category').value = '';
  if ($('#qual-deposit')) $('#qual-deposit').checked = false;
  if ($('#qual-expired')) $('#qual-expired').checked = false;
  if ($('#qual-auth-company')) $('#qual-auth-company').value = '';
  if ($('#qual-brand')) $('#qual-brand').value = '';
  if ($('#qual-auth-brand')) $('#qual-auth-brand').value = '';
}

function renderQualSamples() {
  const box = $('#qual-samples');
  const samples = state.samples?.qualification_samples || [];
  box.innerHTML = samples.map((s) => `<button class="sample-btn" data-id="${escapeHtml(s.id)}">${escapeHtml(s.name)}</button>`).join('');
  box.querySelectorAll('.sample-btn').forEach((btn) => btn.addEventListener('click', () => {
    const sample = samples.find((s) => s.id === btn.dataset.id);
    if (!sample) return;
    box.querySelectorAll('.sample-btn').forEach((b) => b.classList.toggle('active', b === btn));
    fillQualForm(sample);
  }));
}

function fillQualForm(sample) {
  $('#qual-merchant').value = sample.merchant_name || '';
  $('#qual-category').value = sample.category || '';
  const docs = sample.docs || {};
  $('#qual-deposit').checked = !!docs.deposit_paid;
  $('#qual-expired').checked = !!docs.license_expired;
  $('#qual-auth-company').value = docs.auth_company_name || '';
  $('#qual-brand').value = docs.brand_name || '';
  $('#qual-auth-brand').value = docs.auth_brand_name || '';
  // 清理真实文件，改用 demo_docs 模拟样例文件
  $$('#qual-uploads input[type="file"]').forEach((inp) => { inp.value = ''; });
  state.qualDemoDocs = new Set(sample.uploaded_docs || []);
  $$('#qual-uploads .upload-slot').forEach((slot) => {
    const inp = $('input[type="file"]', slot);
    const doc = inp?.dataset.doc || '';
    const em = $('em[data-file-for]', slot);
    const has = state.qualDemoDocs.has(doc);
    slot.classList.toggle('has-file', has);
    if (em) em.textContent = has ? `${doc}_样例.pdf` : '点击上传';
  });
}

async function submitQualification() {
  if (state.qualBusy) return;
  const merchant = $('#qual-merchant').value.trim();
  const category = $('#qual-category').value;
  if (!merchant) { toast('请填写商家主体名称', 'error'); return; }
  if (!category) { toast('请选择申请类目', 'error'); return; }
  const fd = new FormData();
  fd.append('merchant_name', merchant);
  fd.append('category', category);
  fd.append('deposit_paid', $('#qual-deposit').checked ? 'true' : 'false');
  fd.append('license_expired', $('#qual-expired').checked ? 'true' : 'false');
  fd.append('auth_company_name', $('#qual-auth-company').value.trim());
  fd.append('brand_name', $('#qual-brand').value.trim());
  fd.append('auth_brand_name', $('#qual-auth-brand').value.trim());
  if (state.qualPipelineId) fd.append('pipeline_id', state.qualPipelineId);
  const realFileDocs = new Set();
  $$('#qual-uploads input[type="file"]').forEach((inp) => {
    if (inp.files && inp.files[0]) {
      fd.append(inp.dataset.doc, inp.files[0]);
      realFileDocs.add(inp.dataset.doc);
    }
  });
  const demoDocs = Array.from(state.qualDemoDocs).filter((doc) => !realFileDocs.has(doc));
  if (demoDocs.length) fd.append('demo_docs', JSON.stringify(demoDocs));

  state.qualBusy = true;
  const btn = $('#qual-submit');
  const oldText = btn.innerHTML;
  btn.disabled = true;
  btn.textContent = 'AI 三轨初筛中...';
  try {
    const data = await api('/api/qualifications/submit', { method: 'POST', body: fd });
    state.qualId = data.qualification_id;
    if (data.pipeline) {
      state.activePipelineId = data.pipeline.pipeline_id;
      state.activePipeline = data.pipeline;
      updatePipelineCardInDom(data.pipeline);
      if (!state.qualPipelineId) {
        state.qualPipelineId = data.pipeline.pipeline_id;
        state.qualPipelineCategory = data.pipeline.category || category;
      }
    }
    renderQualPipelineBanner();
    renderQualResult(data.display || {}, {
      status: data.status,
      qualification_id: data.qualification_id,
      summary: data.summary,
      issues: data.issues,
      pipeline_id: state.qualPipelineId || (data.pipeline?.pipeline_id || ''),
      pipeline: data.pipeline || findPipelineById(state.qualPipelineId),
      pipeline_category: data.pipeline?.category || category,
    });
    if (data.status === 'pending_review') toast('AI 初筛通过，已提交审核员确认', 'success');
    else toast('AI 初筛未通过，请根据异常项修改后重新提交', 'error');
  } catch (err) {
    toast(err.message, 'error');
  } finally {
    state.qualBusy = false;
    btn.disabled = false;
    btn.innerHTML = oldText;
  }
}

async function loadMerchantQualifications(opts = {}) {
  if (!state.profile || state.profile.role !== 'merchant') return;
  try {
    const data = await api('/api/merchant/qualifications');
    const items = data.items || [];
    if (!items.length) return;
    const rec = items[0];
    state.qualId = rec.qualification_id;
    const pipeline = rec.pipeline_id ? findPipelineById(rec.pipeline_id) : null;
    renderQualResult(rec.display || {}, {
      status: rec.status,
      qualification_id: rec.qualification_id,
      files: rec.files,
      uploaded_labels: rec.uploaded_labels,
      final_summary: rec.final_summary,
      reviewer_decision: rec.reviewer_decision,
      summary: rec.summary,
      issues: rec.issues,
      pipeline_id: rec.pipeline_id || '',
      pipeline,
      pipeline_category: pipeline?.category || rec.category || '',
    });
    renderQualPipelineBanner();
  } catch (err) {
    // 不打断页面，只在控制台提示
    if (!opts.silent) console.warn(err);
  }
}

function renderTrack(track) {
  if (!track) return '';
  const items = (track.items || []).map((item) => {
    const ok = item.status === 'pass';
    return `<div class="track-item"><span class="status-icon ${ok ? 'pass' : 'fail'}">${ok ? '✓' : '!'}</span><div class="ti-text"><b>${escapeHtml(item.name || '')}</b><span>${escapeHtml(item.detail || '')}</span></div></div>`;
  }).join('');
  const ok = track.status === 'pass';
  return `<div class="track-card ${ok ? 'pass' : 'fail'}"><div class="track-head"><b>${escapeHtml(track.name || '')}</b><span class="tag ${ok ? 'green' : 'red'}">${ok ? '通过' : '异常'}</span></div>${items}${track.note ? `<div class="issue-evidence">${escapeHtml(track.note)}</div>` : ''}</div>`;
}

function renderQualResult(display, opts = {}) {
  $('#qual-empty').classList.add('hidden');
  const body = $('#qual-result-body');
  body.classList.remove('hidden');
  const status = opts.status || 'pending_review';
  const qualificationId = opts.qualification_id || display.qualification_id || '';
  const summary = opts.summary || display.summary || '';
  const issues = opts.issues || display.issues || [];
  const filesObj = opts.files || display.files || {};
  const fileList = Object.values(filesObj || {});
  const tracks = [display.track1, display.track2, display.track3].map(renderTrack).join('');

  let badgeClass = 'pending_review';
  let badgeText = '等待审核员确认';
  if (status === 'precheck_failed') { badgeClass = 'precheck_failed'; badgeText = 'AI 初筛未通过'; }
  if (status === 'approved') { badgeClass = 'approved'; badgeText = '审核通过'; }
  if (status === 'rejected') { badgeClass = 'rejected'; badgeText = '审核驳回'; }

  let panel = '';
  if (status === 'precheck_failed') {
    panel = `<div class="final-banner failed"><div class="fb-icon">!</div><div><h4>AI 初筛未通过 · 未进入审核员队列</h4><p>${escapeHtml(summary || '资质资料存在异常，请修正后重新提交。')}</p></div></div>`;
  } else if (status === 'pending_review') {
    panel = `<div class="reviewer-panel"><div class="rp-title">⏸ AI 初筛通过 · 已提交审核员确认</div><p>三轨初筛全部通过，图状态已保存到 checkpointer（interrupt 暂停）。审核员将在「审核任务 → 资质审核」中收到该提交并确认，确认后调用 Command(resume) 恢复执行。</p><span class="pending-tag">⏳ 等待平台审核员处理</span></div>`;
  } else {
    const approved = status === 'approved';
    const comment = opts.reviewer_decision?.comment ? ` 审核意见：${opts.reviewer_decision.comment}` : '';
    panel = `<div class="final-banner ${approved ? 'approved' : 'rejected'}"><div class="fb-icon">${approved ? '✓' : '×'}</div><div><h4>${approved ? '审核员已确认通过 · Command(resume) 已恢复执行' : '审核员已驳回 · Command(resume) 已恢复执行'}</h4><p>${escapeHtml(opts.final_summary || summary)}${escapeHtml(comment)}</p></div></div>`;
  }

  const pipelineId = opts.pipeline_id || display.pipeline_id || '';
  const pipeline = opts.pipeline || null;
  const pipelineCategory = opts.pipeline_category || (pipeline && pipeline.category) || display.category || '';
  let pipelineHtml = '';
  if (pipelineId) {
    if (status === 'precheck_failed') {
      pipelineHtml = `<div class="pipeline-next-step"><div><b>Pipeline 暂未进入下一步</b><span>请根据以上异常项修改资质材料后重新提交；AI 初筛通过并经审核员确认后，可直接继续拍品审查。</span></div></div>`;
    } else if (status === 'pending_review') {
      pipelineHtml = `<div class="pipeline-next-step"><div><b>下一步：等待审核员确认资质</b><span>审核员确认通过后，此处会自动出现「继续下一步：拍品审查」按钮；也可回到统一入口查看 Pipeline 进度。</span></div><button class="btn small" data-goto="unified">查看统一入口</button></div>`;
    } else if (status === 'approved') {
      if (pipeline && pipeline.status === 'completed') {
        pipelineHtml = `<div class="pipeline-next-step"><div><b>Pipeline 已完成</b><span>拍品审查已执行完成，可查看记录或回到统一入口查看完整链路。</span></div><button class="btn small" data-goto="unified">查看 Pipeline 结果 →</button></div>`;
      } else {
        pipelineHtml = `<div class="pipeline-next-step"><div><b>下一步：拍品审查</b><span>资质已确认通过${pipelineCategory ? `（类目：${escapeHtml(pipelineCategory)}）` : ''}，请继续上传拍品并执行拍品审查。</span></div><button class="btn primary small" data-goto="listing" data-pipeline-id="${escapeHtml(pipelineId)}" data-pipeline-category="${escapeHtml(pipelineCategory)}">继续下一步：拍品审查 →</button></div>`;
      }
    } else if (status === 'rejected') {
      pipelineHtml = `<div class="pipeline-next-step"><div><b>Pipeline 已中止</b><span>资质审核被驳回，拍品审查未执行。可修改后重新发起或重新提交资质。</span></div></div>`;
    }
  }

  const filesHtml = fileList.length ? `
    <div class="section-label">已提交文件</div>
    <div class="doc-chip-list" style="margin-bottom:16px">${fileList.map((f) => `<span class="doc-chip">${escapeHtml(f.doc || '')}<small>${escapeHtml(f.name || '')} · ${formatSize(f.size)}${f.sample ? ' · 样例' : ''}</small></span>`).join('')}</div>` : '';

  const issueHtml = issues.length ? `<div class="section-label">异常汇总</div><div class="issue-list">${issues.map((i) => `<div class="issue-card high"><div class="issue-head"><span class="tag red">异常</span><span class="issue-title">${escapeHtml(i.name || '')}</span></div><div class="issue-desc">${escapeHtml(i.detail || '')}</div><div class="issue-meta"><span>${escapeHtml(i.track || '')}</span></div></div>`).join('')}</div>` : '';

  body.innerHTML = `
    <div class="result-inner">
      <div class="result-head">
        <div><h3>资质审核结果 <span class="mini-tag">${escapeHtml(qualificationId)}</span></h3><p>${escapeHtml(display.category || '')} · ${escapeHtml(display.merchant_name || '')}</p></div>
        <span class="decision-badge ${badgeClass}">${badgeText}</span>
      </div>
      ${panel}
      ${pipelineHtml}
      <div class="summary-text">${escapeHtml(summary)}</div>
      ${filesHtml}
      <div class="section-label">三轨初筛结果</div>
      <div class="tracks-grid">${tracks}</div>
      ${issueHtml}
    </div>`;
  const resultCard = $('#qual-result');
  if (resultCard) resultCard.scrollTop = 0;
}

/* ================= Appeal ================= */
function populateAppealSelect(cases) {
  const sel = $('#appeal-case-select');
  if (!sel) return;
  const current = sel.value;
  sel.innerHTML = cases.map((c) => `<option value="${escapeHtml(c.case_id)}">${escapeHtml(c.case_id)} · ${escapeHtml(c.violation_type)}</option>`).join('');
  if (current && cases.some((c) => c.case_id === current)) sel.value = current;
}

function resetAppealConversation() {
  state.appealId = null;
  state.appealStageIndex = 0;
  state.appealDone = false;
  state.appealReview = null;
  state.appealFiles = [];
  const messages = $('#appeal-messages');
  if (messages) {
    messages.innerHTML = `<div class="msg assistant"><div class="msg-avatar amber">A</div><div class="msg-body"><div class="msg-bubble">请选择左侧违规案例并点击「开始申诉」，我会带您走完通知解读、证据提交、事实核验、整改方案和复核报告五个阶段。</div><div class="msg-meta"><span>申诉整改 Agent</span><span>刚刚</span></div></div></div>`;
  }
  const reportWrap = $('#appeal-report-wrap');
  if (reportWrap) { reportWrap.classList.add('hidden'); reportWrap.innerHTML = ''; }
  clearAppealUploadInputs();
  renderStageBar(0, false);
  renderReviewBanner();
  updateAppealUploadCard('', false);
  renderFiles([]);
  const caseObj = getSelectedAppealCase();
  if (caseObj) renderEvidence(caseObj.required_evidence || [], [], caseObj.required_evidence || []);
  renderAppealQuick('', false);
  updateAppealControls();
}

function getSelectedAppealCase() {
  const cases = state.samples?.appeal_cases || [];
  const sel = $('#appeal-case-select');
  return cases.find((c) => c.case_id === (sel?.value || '')) || cases[0] || null;
}

function renderAppealCase(caseObj) {
  if (!caseObj) {
    $('#appeal-case-info').innerHTML = '<div class="empty-small">当前商家暂无违规申诉案例。可切换其他商家店铺体验申诉流程。</div>';
    return;
  }
  $('#appeal-case-info').innerHTML = `
    <div class="case-row"><span>租户</span><b>${escapeHtml(caseObj.tenant_id || '')} · ${escapeHtml(caseObj.tenant_name || '')}</b></div>
    <div class="case-row"><span>商家店铺</span><b>${escapeHtml(caseObj.merchant_id || '')} · ${escapeHtml(caseObj.shop_name || '')}</b></div>
    <div class="case-row"><span>违规类型</span><b>${escapeHtml(caseObj.violation_type)}</b></div>
    <div class="case-row"><span>处罚</span><b>${escapeHtml(caseObj.penalty)}</b></div>
    <div class="case-row"><span>规则依据</span><b>${escapeHtml(caseObj.rule_basis)}</b></div>
    <div class="case-desc">${escapeHtml(caseObj.description)}</div>`;
}

async function initAppealView() {
  const cases = state.samples?.appeal_cases || [];
  const sel = $('#appeal-case-select');
  const startBtn = $('#appeal-start');
  if (!cases.length) {
    if (sel) sel.innerHTML = '<option value="">暂无违规案例</option>';
    renderAppealCase(null);
    if (startBtn) { startBtn.disabled = true; startBtn.textContent = '暂无可申诉案例'; }
    resetAppealConversation();
    renderStageBar(0, false);
    return;
  }
  populateAppealSelect(cases);
  if (startBtn) startBtn.disabled = false;
  if (!state.appealId) {
    const selected = getSelectedAppealCase();
    renderAppealCase(selected);
    const restored = await restoreLatestAppeal(cases);
    if (!restored) resetAppealConversation();
  } else {
    renderAppealCase(getSelectedAppealCase());
    renderStageBar(state.appealStageIndex, state.appealDone);
    updateAppealUploadCard(state.appealDone ? '' : APPEAL_STAGES[state.appealStageIndex] || '', state.appealDone);
    renderReviewBanner();
    renderFiles(state.appealFiles);
    updateAppealControls();
  }
}

async function restoreLatestAppeal(cases) {
  let data;
  try { data = await api('/api/merchant/appeals'); } catch (_) { return false; }
  const items = data?.items || [];
  if (!items.length) return false;
  const rec = items[0];
  const caseObj = cases.find((c) => c.case_id === rec.case_id);
  if (!caseObj) return false;
  const sel = $('#appeal-case-select');
  if (sel) sel.value = rec.case_id;
  renderAppealCase(caseObj);
  state.appealId = rec.appeal_id;
  state.appealStageIndex = rec.stage_index ?? Math.max(0, APPEAL_STAGES.indexOf(rec.stage));
  state.appealDone = rec.stage === '已完成';
  state.appealReview = {
    review_status: rec.review_status || 'draft',
    penalty_revoked: !!rec.penalty_revoked,
    review_result: rec.review_result || '',
    reviewer_decision: rec.reviewer_decision || null,
  };
  state.appealFiles = rec.evidence_files || [];

  const messages = $('#appeal-messages');
  messages.innerHTML = '';
  const history = rec.history || [];
  history.forEach((m) => {
    if (m.role === 'user') appendAppealMessage('user', m.content || '');
    else appendAppealMessage('assistant', m.content || '');
  });
  if (!history.length && rec.description) {
    appendAppealMessage('assistant', `您好，我是申诉整改助手。您收到的是「${rec.violation_type}」处罚：${rec.penalty}，依据 ${rec.rule_basis}。`);
  }
  renderStageBar(state.appealStageIndex, state.appealDone);
  renderEvidence(rec.required_evidence || [], rec.evidence_list || [], rec.evidence_gaps || []);
  renderFiles(state.appealFiles);
  renderReviewBanner();
  if (rec.report) renderAppealReport(rec.report);
  else { const rw = $('#appeal-report-wrap'); if (rw) { rw.classList.add('hidden'); rw.innerHTML = ''; } }
  renderAppealQuick(rec.stage || '', state.appealDone);
  updateAppealUploadCard(state.appealDone ? '' : (rec.stage || ''), state.appealDone);
  updateAppealControls();
  return true;
}

function renderStageBar(index, done) {
  const box = $('#appeal-stages');
  if (!box) return;
  box.innerHTML = APPEAL_STAGES.map((label, i) => {
    let cls = '';
    if (done || i < index) cls = 'done';
    else if (i === index) cls = 'active';
    return `<div class="stage-node ${cls}"><div class="stage-dot">${(done || i < index) ? '✓' : i + 1}</div><div class="stage-label">${escapeHtml(label)}</div></div>`;
  }).join('');
}

function renderEvidence(required, submitted, gaps) {
  const list = $('#appeal-evidence-list');
  const req = required || [];
  const sub = submitted || [];
  const doneCount = req.filter((r) => sub.includes(r)).length;
  $('#appeal-evidence-count').textContent = `${doneCount} / ${req.length}`;
  const items = req.length ? req : sub;
  list.innerHTML = items.map((item) => {
    const done = sub.includes(item);
    return `<div class="evidence-item ${done ? 'done' : 'gap'}"><span class="ev-dot">${done ? '✓' : '!'}</span><span>${escapeHtml(item)}</span>${done ? '' : '<span class="mini-tag amber" style="margin-left:auto">待补充</span>'}</div>`;
  }).join('') || '<div class="empty-small">暂无证据要求</div>';
}

function renderFiles(files) {
  const box = $('#appeal-files-list');
  if (!box) return;
  const list = files || [];
  box.innerHTML = list.length ? list.map((f) => `<div class="file-item"><span class="file-doc">${escapeHtml(f.doc || '证据文件')}</span><span class="file-name">${escapeHtml(f.name || '')}</span><span class="file-size">${formatSize(f.size)}</span></div>`).join('') : '';
}

function renderReviewBanner() {
  const box = $('#appeal-review-banner');
  if (!box) return;
  const r = state.appealReview;
  if (!state.appealId || !r || !r.review_status || r.review_status === 'draft') {
    box.className = 'review-banner hidden';
    box.innerHTML = '';
    return;
  }
  const comment = r.reviewer_decision?.comment ? `<div style="margin-top:4px">审核意见：${escapeHtml(r.reviewer_decision.comment)}</div>` : '';
  if (r.review_status === 'pending_review') {
    box.className = 'review-banner pending';
    box.innerHTML = `<b>⏳ 证据已提交审核员</b>审核员端「申诉证据」待办已收到您上传的证据，等待审核员判断证据是否充足。`;
  } else if (r.review_status === 'reviewed') {
    if (r.penalty_revoked) {
      box.className = 'review-banner approved';
      box.innerHTML = `<b>✓ 审核结果：证据充足 · 已撤销违规处罚</b>${escapeHtml(r.review_result || '')}${comment}`;
    } else {
      box.className = 'review-banner rejected';
      box.innerHTML = `<b>× 审核结果：证据不足 · 维持原处罚</b>${escapeHtml(r.review_result || '')}${comment}`;
    }
  } else {
    box.className = 'review-banner hidden';
    box.innerHTML = '';
  }
}

function appendAppealMessage(role, content) {
  const wrap = document.createElement('div');
  wrap.className = `msg ${role}`;
  const avatar = role === 'user' ? '<div class="msg-avatar user">我</div>' : '<div class="msg-avatar amber">A</div>';
  const who = role === 'user' ? '商家' : '申诉整改 Agent';
  wrap.innerHTML = `${avatar}<div class="msg-body"><div class="msg-bubble">${nl2br(content)}</div><div class="msg-meta"><span>${who}</span><span>刚刚</span></div></div>`;
  $('#appeal-messages').appendChild(wrap);
  scrollToBottom($('#appeal-messages'));
}

function renderAppealQuick(stage, done) {
  const box = $('#appeal-quick');
  if (!box) return;
  if (done || !state.appealId) { box.innerHTML = ''; return; }
  const map = {
    '通知解读': ['我知道了，请继续'],
    '证据提交': ['我提交了品牌授权书和质检报告', '我提交了商品实拍图和沟通记录', '我提交了整改截图'],
    '事实核验': ['请核对证据', '证据已核对，请继续'],
    '整改方案': ['同意整改方案'],
    '复核报告': ['请生成复核报告'],
  };
  const items = map[stage] || [];
  box.innerHTML = items.map((t) => `<button class="suggest-chip" data-say="${escapeHtml(t)}">${escapeHtml(t)}</button>`).join('');
  box.querySelectorAll('.suggest-chip').forEach((b) => b.addEventListener('click', () => sendAppeal(b.dataset.say)));
}

function updateAppealUploadCard(stage, done) {
  const card = $('#appeal-upload-card');
  if (!card) return;
  const show = !!state.appealId && !done && stage === '证据提交';
  card.classList.toggle('hidden', !show);
  if (show) {
    const pending = state.appealReview?.review_status === 'pending_review';
    const title = $('.upload-card-title', card);
    if (title) title.textContent = pending ? '📎 已提交审核员 · 可继续补充证据' : '📎 证据提交 · 请上传证据文件';
  }
}

function updateAppealControls() {
  const input = $('#appeal-input');
  const send = $('#appeal-send');
  const startBtn = $('#appeal-start');
  const hasCases = (state.samples?.appeal_cases || []).length > 0;
  if (input) {
    input.disabled = state.appealDone || !hasCases;
    input.placeholder = state.appealDone ? '申诉已完成，可重新选择案例' : '输入申诉说明，例如：我提交了品牌授权书和质检报告';
  }
  if (send) send.disabled = state.appealDone || !hasCases;
  if (startBtn && hasCases) startBtn.textContent = state.appealId ? '重新开始申诉' : '开始申诉';
}

function clearAppealUploadInputs() {
  $$('#appeal-upload-card input[type="file"]').forEach((inp) => { inp.value = ''; });
  $$('#appeal-upload-card .upload-slot').forEach((slot) => slot.classList.remove('has-file'));
  $$('#appeal-upload-card em[data-evidence-file-for]').forEach((em) => { em.textContent = '点击上传'; });
}

function applyAppealResult(data) {
  if (data.stage) {
    state.appealStageIndex = data.stage_index ?? Math.max(0, APPEAL_STAGES.indexOf(data.stage));
  }
  if (typeof data.done === 'boolean') state.appealDone = data.done;
  if ('review_status' in data) {
    state.appealReview = {
      review_status: data.review_status,
      penalty_revoked: !!data.penalty_revoked,
      review_result: data.review_result || '',
      reviewer_decision: data.reviewer_decision ?? state.appealReview?.reviewer_decision ?? null,
    };
  }
  if (Array.isArray(data.evidence_files)) state.appealFiles = data.evidence_files;
  renderStageBar(state.appealStageIndex, state.appealDone);
  renderEvidence(data.required_evidence || [], data.evidence_list || [], data.evidence_gaps || []);
  renderFiles(state.appealFiles);
  renderReviewBanner();
  renderAppealQuick(data.stage || '', state.appealDone);
  if (data.report) renderAppealReport(data.report);
  updateAppealUploadCard(state.appealDone ? '' : (data.stage || ''), state.appealDone);
  updateAppealControls();
}

function syncAppealFromRecords(data) {
  if (!state.appealId) return;
  const rec = (data.appeals || []).find((a) => a.appeal_id === state.appealId);
  if (!rec) return;
  state.appealReview = {
    review_status: rec.review_status || 'draft',
    penalty_revoked: !!rec.penalty_revoked,
    review_result: rec.review_result || '',
    reviewer_decision: rec.reviewer_decision || null,
  };
  if (Array.isArray(rec.evidence_files)) state.appealFiles = rec.evidence_files;
  if (Array.isArray(rec.evidence_list)) {
    renderEvidence(rec.required_evidence || getSelectedAppealCase()?.required_evidence || [], rec.evidence_list || [], rec.evidence_gaps || []);
  }
  renderFiles(state.appealFiles);
  renderReviewBanner();
  const stage = state.appealDone ? '' : (rec.stage || APPEAL_STAGES[state.appealStageIndex] || '');
  updateAppealUploadCard(stage, state.appealDone);
}

function renderAppealReport(report) {
  const wrap = $('#appeal-report-wrap');
  wrap.classList.remove('hidden');
  wrap.innerHTML = `<div class="report-head"><h3>📄 ${escapeHtml(report.title || '申诉复核报告')}</h3><span class="report-badge">${report.evidence_complete ? '证据完整' : '证据有缺口'}</span></div>
    <div class="report-grid">
      <div class="report-section"><h4>基本信息</h4><p>案例：${escapeHtml(report.case_id || '')}</p><p>商家：${escapeHtml(report.merchant_name || '')}</p><p>违规类型：${escapeHtml(report.violation_type || '')}</p><p>规则依据：${escapeHtml(report.rule_basis || '')}</p></div>
      <div class="report-section"><h4>复核结论</h4><p>${escapeHtml(report.summary || '')}</p><p><b>建议：</b>${escapeHtml(report.recommendation || '')}</p><p><b>置信度：</b>${Math.round((report.confidence || 0) * 100)}%</p></div>
      <div class="report-section"><h4>已提交证据</h4><ul>${(report.evidence_submitted || []).map((e) => `<li>${escapeHtml(e)}</li>`).join('') || '<li>暂无</li>'}</ul></div>
      <div class="report-section"><h4>证据缺口 / 复核发现</h4><ul>${(report.findings || []).map((f) => `<li>${escapeHtml(f)}</li>`).join('')}</ul></div>
    </div>`;
  wrap.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
}

async function startAppeal() {
  if (state.appealBusy) return;
  const caseId = $('#appeal-case-select').value;
  if (!caseId) { toast('请选择违规案例', 'error'); return; }
  state.appealBusy = true;
  const btn = $('#appeal-start');
  const oldText = btn.textContent;
  btn.disabled = true;
  btn.textContent = '启动申诉流程...';
  try {
    const data = await api('/api/appeals/start', { method: 'POST', body: { case_id: caseId } });
    state.appealId = data.appeal_id;
    state.appealStageIndex = data.stage_index ?? 0;
    state.appealDone = false;
    state.appealReview = { review_status: 'draft', penalty_revoked: false, review_result: '', reviewer_decision: null };
    state.appealFiles = data.evidence_files || [];
    const reportWrap = $('#appeal-report-wrap');
    reportWrap.classList.add('hidden');
    reportWrap.innerHTML = '';
    $('#appeal-messages').innerHTML = '';
    clearAppealUploadInputs();
    appendAppealMessage('assistant', data.reply || '');
    const caseObj = (state.samples?.appeal_cases || []).find((c) => c.case_id === data.case_id);
    if (caseObj) renderAppealCase(caseObj);
    applyAppealResult(data);
    toast('申诉流程已启动，checkpointer 已初始化', 'success');
  } catch (err) {
    toast(err.message, 'error');
  } finally {
    state.appealBusy = false;
    btn.disabled = false;
    btn.textContent = state.appealId ? '重新开始申诉' : oldText;
  }
}

async function sendAppeal(text) {
  const message = (text || '').trim();
  if (!message || state.appealBusy || state.appealDone) return;
  if (!state.appealId) { toast('请先点击「开始申诉」', 'error'); return; }
  state.appealBusy = true;
  const input = $('#appeal-input');
  const btn = $('#appeal-send');
  input.value = '';
  input.disabled = true;
  btn.disabled = true;
  appendAppealMessage('user', message);
  const typing = appendTyping($('#appeal-messages'), 'amber', 'A');
  try {
    const data = await api(`/api/appeals/${state.appealId}/chat`, { method: 'POST', body: { message } });
    typing.remove();
    appendAppealMessage('assistant', data.reply || '');
    applyAppealResult(data);
  } catch (err) {
    typing.remove();
    appendAppealMessage('assistant', '抱歉，请求失败：' + err.message);
    toast(err.message, 'error');
  } finally {
    state.appealBusy = false;
    input.disabled = state.appealDone;
    btn.disabled = state.appealDone;
    input.focus({ preventScroll: true });
  }
}

async function uploadAppealEvidence() {
  if (state.appealBusy) return;
  if (!state.appealId) { toast('请先开始申诉', 'error'); return; }
  const fd = new FormData();
  let count = 0;
  $$('#appeal-upload-card input[type="file"]').forEach((inp) => {
    if (inp.files && inp.files[0]) {
      fd.append(inp.dataset.evidenceDoc, inp.files[0]);
      count += 1;
    }
  });
  if (!count) { toast('请先选择要上传的证据文件', 'error'); return; }
  state.appealBusy = true;
  const btn = $('#appeal-evidence-upload-btn');
  const oldText = btn.textContent;
  btn.disabled = true;
  btn.textContent = '上传中...';
  try {
    const data = await api(`/api/appeals/${state.appealId}/evidence`, { method: 'POST', body: fd });
    state.appealReview = {
      review_status: data.review_status,
      penalty_revoked: !!data.penalty_revoked,
      review_result: data.review_result || '',
      reviewer_decision: state.appealReview?.reviewer_decision || null,
    };
    state.appealFiles = data.evidence_files || [];
    // 从案例要求 + 已提交列表渲染证据清单
    const caseObj = getSelectedAppealCase();
    renderEvidence(caseObj?.required_evidence || [], data.evidence_list || [], data.evidence_gaps || []);
    renderFiles(state.appealFiles);
    renderReviewBanner();
    updateAppealUploadCard('证据提交', false);
    clearAppealUploadInputs();
    const names = (state.appealFiles || []).slice(-count).map((f) => `${f.doc}（${f.name}）`).join('、');
    appendAppealMessage('assistant', `已收到您上传的证据：${names}。证据已提交平台审核员审核，请等待审核结果。`);
    toast('证据已上传并提交审核员', 'success');
  } catch (err) {
    toast(err.message, 'error');
  } finally {
    state.appealBusy = false;
    btn.disabled = false;
    btn.textContent = oldText;
  }
}

/* ================= Reviewer ================= */
function resetReviewerUI() {
  const list = $('#reviewer-task-list');
  if (list) list.innerHTML = '';
  const tenants = $('#reviewer-tenants');
  if (tenants) tenants.innerHTML = '';
  const summary = $('#reviewer-pending-summary');
  if (summary) summary.innerHTML = '';
  ['rv-tenants', 'rv-merchants', 'rv-pending-qual', 'rv-pending-listings', 'rv-pending-appeals'].forEach((id) => {
    const el = document.getElementById(id); if (el) el.textContent = '—';
  });
  ['rv-processed-total', 'rv-processed-qual', 'rv-processed-listings', 'rv-processed-appeals',
    'rv-qual-approved', 'rv-qual-rejected', 'rv-listing-approved', 'rv-listing-rejected',
    'rv-appeal-revoked', 'rv-appeal-maintained'].forEach((id) => setText(id, '0'));
  setText('nav-reviewer-badge', '0');
}

function updateReviewerBadge() {
  const total = (state.reviewerTasks.qual?.length || 0) + (state.reviewerTasks.listing?.length || 0) + (state.reviewerTasks.appeal?.length || 0);
  setText('nav-reviewer-badge', total);
}

function updateReviewerStatsUI(data) {
  if (!data) return;
  if (data.pending_qualifications !== undefined) {
    setText('rv-pending-qual', data.pending_qualifications);
    setText('rv-pending-listings', data.pending_listings);
    setText('rv-pending-appeals', data.pending_appeals);
    const pendingTotal = data.pending_total ?? ((data.pending_qualifications || 0) + (data.pending_listings || 0) + (data.pending_appeals || 0));
    setText('nav-reviewer-badge', pendingTotal);
    setText('tab-count-qual', data.pending_qualifications);
    setText('tab-count-listing', data.pending_listings);
    setText('tab-count-appeal', data.pending_appeals);
    renderReviewerPendingSummary(data);
  }
  if (data.processed_total !== undefined) {
    setText('rv-processed-total', data.processed_total);
    setText('rv-processed-qual', data.processed_qualifications);
    setText('rv-processed-listings', data.processed_listings);
    setText('rv-processed-appeals', data.processed_appeals);
    setText('rv-qual-approved', data.qualification_approved);
    setText('rv-qual-rejected', data.qualification_rejected);
    setText('rv-listing-approved', data.listing_approved);
    setText('rv-listing-rejected', data.listing_rejected);
    setText('rv-appeal-revoked', data.appeal_revoked);
    setText('rv-appeal-maintained', data.appeal_maintained);
  }
}

function renderReviewerTenants(tenants) {
  const box = $('#reviewer-tenants');
  box.innerHTML = (tenants || []).map((t) => {
    const merchants = t.merchants || [];
    const rows = merchants.map((m) => `
      <div class="merchant-row">
        <div class="merchant-main">
          <div class="merchant-line"><b>${escapeHtml(m.shop_name)}</b><span class="tenant-id-badge">${escapeHtml(m.id)}</span></div>
          <div class="merchant-sub">${escapeHtml(m.name)}</div>
        </div>
        <div class="merchant-tags"><span class="mini-tag purple">租户 ${escapeHtml(t.id)}</span></div>
      </div>`).join('');
    return `<div class="tenant-block">
      <div class="tenant-head">
        <div class="tenant-head-left"><span class="tenant-id-badge">${escapeHtml(t.id)}</span><b>${escapeHtml(t.name)}</b></div>
        <span class="tenant-count">${merchants.length} 家店铺</span>
      </div>
      ${rows || '<div class="empty-small">暂无商家</div>'}
    </div>`;
  }).join('') || '<div class="empty-small">暂无租户数据</div>';
}

function renderReviewerPendingSummary(data) {
  const box = $('#reviewer-pending-summary');
  const rows = [
    { tab: 'qual', label: '待确认资质审核', desc: 'AI 三轨初筛通过后进入', count: data.pending_qualifications || 0, cls: 'amber', icon: '<path d="M12 3l7 3v5c0 4.5-2.8 8.3-7 10-4.2-1.7-7-5.5-7-10V6l7-3z"/><path d="M9.2 12.2l2 2 3.6-4"/>', bg: '#ecfdf5', color: '#059669' },
    { tab: 'listing', label: '低分拍品待复核', desc: '得分 < 80 或转人工/驳回', count: data.pending_listings || 0, cls: 'emerald', icon: '<path d="M20.6 13.4l-7.2 7.2a2 2 0 01-2.8 0L3 13V3h10l7.6 7.6a2 2 0 010 2.8z"/><circle cx="7.5" cy="7.5" r="1.2"/>', bg: '#fffbeb', color: '#d97706' },
    { tab: 'appeal', label: '申诉证据待审核', desc: '商家上传证据后进入', count: data.pending_appeals || 0, cls: 'rose', icon: '<path d="M14 2H6a2 2 0 00-2 2v16a2 2 0 002 2h12a2 2 0 002-2V8z"/><path d="M14 2v6h6M8 13h8M8 17h5"/>', bg: '#fff1f2', color: '#e11d48' },
  ];
  box.innerHTML = rows.map((r) => `
    <div class="pending-row" data-pending-tab="${r.tab}">
      <span class="pending-icon" style="background:${r.bg};color:${r.color}"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">${r.icon}</svg></span>
      <div class="pending-info"><b>${r.label}</b><span>${r.desc}</span></div>
      <span class="pending-count ${r.cls}">${r.count}</span>
    </div>`).join('');
}

async function loadReviewerOverview(opts = {}) {
  if (!state.profile || state.profile.role !== 'reviewer') return;
  try {
    const data = await api('/api/reviewer/overview');
    state.reviewerOverview = data;
    state.reviewerSignature = data.pending_signature ?? state.reviewerSignature;
    state.reviewerPendingTotal = data.pending_total ?? state.reviewerPendingTotal;
    setText('rv-tenants', data.tenants_count);
    setText('rv-merchants', data.merchants_count);
    setText('rv-tenant-meta', `${data.tenants_count} 个租户 · ${data.merchants_count} 家店铺`);
    applyLlmInfo(data);
    renderRadar($('#reviewer-radar'), data.radar);
    renderTrend($('#reviewer-trend'), data.trend);
    renderReviewerTenants(data.tenants || []);
    updateReviewerStatsUI(data);
  } catch (err) {
    if (!opts.silent) toast(err.message, 'error');
  }
}

function syncReviewerTabs() {
  $$('#reviewer-tabs .rtab').forEach((btn) => btn.classList.toggle('active', btn.dataset.rtab === state.reviewerTab));
}

async function loadReviewerInbox(opts = {}) {
  if (!state.profile || state.profile.role !== 'reviewer') return;
  try {
    const [qual, listing, appeal, counters] = await Promise.all([
      api('/api/reviewer/qualifications'),
      api('/api/reviewer/listing-tasks'),
      api('/api/reviewer/appeal-tasks'),
      api('/api/reviewer/counters'),
    ]);
    state.reviewerTasks = {
      qual: qual.items || [],
      listing: listing.items || [],
      appeal: appeal.items || [],
    };
    state.reviewerSignature = counters.pending_signature;
    state.reviewerPendingTotal = counters.pending_total;
    updateReviewerStatsUI(counters);
    setText('tab-count-qual', state.reviewerTasks.qual.length);
    setText('tab-count-listing', state.reviewerTasks.listing.length);
    setText('tab-count-appeal', state.reviewerTasks.appeal.length);
    updateReviewerBadge();
    syncReviewerTabs();
    renderReviewerTasks();
  } catch (err) {
    if (!opts.silent) toast(err.message, 'error');
  }
}

function renderMiniTrack(track) {
  if (!track) return '';
  const items = (track.items || []).map((item) => {
    const ok = item.status === 'pass';
    return `<div class="track-mini-item ${ok ? '' : 'fail'}"><b>${ok ? '✓' : '!'}</b><span>${escapeHtml(item.name || '')}：${escapeHtml(item.detail || '')}</span></div>`;
  }).join('');
  const ok = track.status === 'pass';
  return `<div class="track-mini ${ok ? 'pass' : 'fail'}"><div class="track-mini-head"><span>${escapeHtml(track.name || '')}</span><span class="tag ${ok ? 'green' : 'red'}">${ok ? '通过' : '异常'}</span></div><div class="track-mini-items">${items}</div></div>`;
}

function renderReviewerQualTask(rec) {
  const d = rec.display || {};
  const id = rec.qualification_id || '';
  const files = Object.values(rec.files || d.files || {});
  const docsHtml = files.length
    ? `<div class="doc-chip-list">${files.map((f) => `<span class="doc-chip">${escapeHtml(f.doc || '')}<small>${escapeHtml(f.name || '')} · ${formatSize(f.size)}${f.sample ? ' · 样例' : ''}</small></span>`).join('')}</div>`
    : '<div class="empty-small">未上传文件</div>';
  const tracks = [d.track1, d.track2, d.track3].filter(Boolean).map(renderMiniTrack).join('');
  const tenantLine = `${rec.tenant_id || d.tenant_id || '—'} · ${rec.tenant_name || d.tenant_name || '—'}`;
  const shopLine = `${rec.merchant_id || d.merchant_id || '—'} · ${rec.shop_name || d.shop_name || '—'}`;
  return `<article class="task-card">
    <div class="task-head">
      <div>
        <h3>资质审核 · ${escapeHtml(rec.category || d.category || '')} <span class="mini-tag">${escapeHtml(id)}</span></h3>
        <p>${escapeHtml(tenantLine)} · ${escapeHtml(shopLine)} · 提交于 ${escapeHtml(rec.submitted_at || '—')}</p>
      </div>
      <span class="tag green">AI 初筛通过 · 待确认</span>
    </div>
    <div class="task-body">
      <div class="task-info-grid">
        <div class="task-info"><span>租户 ID</span><b>${escapeHtml(rec.tenant_id || d.tenant_id || '—')}</b></div>
        <div class="task-info"><span>商家店铺 ID</span><b>${escapeHtml(rec.merchant_id || d.merchant_id || '—')}</b></div>
        <div class="task-info"><span>商家主体</span><b title="${escapeHtml(rec.merchant_name || d.merchant_name || '')}">${escapeHtml(rec.merchant_name || d.merchant_name || '—')}</b></div>
        <div class="task-info"><span>申请类目</span><b>${escapeHtml(rec.category || d.category || '—')}</b></div>
      </div>
      <div><div class="task-section-title">提交的文件</div>${docsHtml}</div>
      <div><div class="task-section-title">AI 三轨初筛结果</div><div class="qual-mini-grid">${tracks}</div></div>
      <div class="task-issue warn">${escapeHtml(rec.summary || d.summary || '')}</div>
    </div>
    <div class="task-actions">
      <input class="input task-comment" placeholder="审核意见（可选）" />
      <button class="btn success small" data-review-type="qual" data-review-id="${escapeHtml(id)}" data-review-action="approve">✓ 确认通过</button>
      <button class="btn danger small" data-review-type="qual" data-review-id="${escapeHtml(id)}" data-review-action="reject">× 驳回</button>
    </div>
  </article>`;
}

function renderReviewerListingTask(rec) {
  const l = rec.listing || {};
  const id = rec.review_id || '';
  const decision = rec.decision || 'manual';
  const label = rec.decision_label || { pass: '通过', manual: '转人工', reject: '驳回' }[decision] || decision;
  const score = Number(rec.weighted_score || 0);
  const dims = (rec.dimension_scores || []).map((d) => {
    const s = Math.max(0, Math.min(100, Number(d.score || 0)));
    const cls = s < 60 ? 'low' : s < 85 ? 'mid' : '';
    return `<div class="dim-row"><div class="dim-name">${escapeHtml(d.name)}<small>权重 ${Math.round((d.weight || 0) * 100)}%</small></div><div class="dim-track"><div class="dim-fill ${cls}" style="width:${s}%"></div></div><div class="dim-score">${s}</div></div>`;
  }).join('');
  const issues = (rec.issues || []).map((issue) => {
    const p = issue.priority || 'medium';
    const pClass = p === 'high' ? 'red' : p === 'medium' ? 'amber' : 'purple';
    return `<div class="issue-card ${escapeHtml(p)}">
      <div class="issue-head"><span class="tag ${pClass}">${p === 'high' ? '高' : p === 'medium' ? '中' : '低'}风险</span><span class="tag purple">${escapeHtml(issue.dimension || '')}</span><span class="issue-title">${escapeHtml(issue.description || '')}</span></div>
      <div class="issue-meta"><span>定位：${escapeHtml(issue.location || '—')}</span><span>依据：${escapeHtml(issue.rule || '—')}</span></div>
      ${issue.evidence ? `<div class="issue-evidence">证据：${escapeHtml(issue.evidence)}</div>` : ''}
      ${issue.suggestion ? `<div class="issue-suggestion">→ ${escapeHtml(issue.suggestion)}</div>` : ''}
    </div>`;
  }).join('');
  return `<article class="task-card">
    <div class="task-head">
      <div>
        <h3>低分拍品复核 · ${escapeHtml(l.title || '')} <span class="mini-tag">${escapeHtml(id)}</span></h3>
        <p>${escapeHtml(rec.tenant_id || '')} ${escapeHtml(rec.tenant_name || '')} · ${escapeHtml(rec.merchant_id || '')} ${escapeHtml(rec.shop_name || '')} · 提交于 ${escapeHtml(rec.submitted_at || '—')}</p>
      </div>
      <span class="decision-badge ${escapeHtml(decision)}">AI 结论：${escapeHtml(label)}</span>
    </div>
    <div class="task-body">
      <div class="task-info-grid">
        <div class="task-info"><span>租户 ID</span><b>${escapeHtml(rec.tenant_id || '—')}</b></div>
        <div class="task-info"><span>商家店铺 ID</span><b>${escapeHtml(rec.merchant_id || '—')}</b></div>
        <div class="task-info"><span>所属类目</span><b>${escapeHtml(l.category || '—')}</b></div>
        <div class="task-info"><span>价格</span><b>¥ ${escapeHtml(l.price ?? '—')}</b></div>
      </div>
      <div class="task-score-line">
        <span class="task-score" style="color:${score < 80 ? '#e11d48' : '#d97706'}">${score}</span>
        <span class="mini-tag">六维加权得分</span>
        <span class="mini-tag">置信度 ${Math.round((rec.confidence || 0) * 100)}%</span>
        <span class="mini-tag">问题 ${(rec.issues || []).length} 项</span>
        <span class="tiny">详情：${escapeHtml(l.description || '')}</span>
      </div>
      <div><div class="task-section-title">六维评分</div><div class="dim-list" style="margin-bottom:0">${dims}</div></div>
      <div><div class="task-section-title">违规清单</div><div class="issue-list">${issues || '<div class="empty-small">未发现违规项</div>'}</div></div>
      <div class="task-issue warn">${escapeHtml(rec.summary || '')}</div>
    </div>
    <div class="task-actions">
      <input class="input task-comment" placeholder="复核意见（可选）" />
      <button class="btn success small" data-review-type="listing" data-review-id="${escapeHtml(id)}" data-review-action="approve">✓ 通过发布</button>
      <button class="btn danger small" data-review-type="listing" data-review-id="${escapeHtml(id)}" data-review-action="reject">× 驳回拍品</button>
    </div>
  </article>`;
}

function renderReviewerAppealTask(rec) {
  const id = rec.appeal_id || '';
  const files = rec.evidence_files || [];
  const filesHtml = files.length
    ? `<div class="doc-chip-list">${files.map((f) => `<span class="doc-chip">${escapeHtml(f.doc || '证据')}<small>${escapeHtml(f.name || '')} · ${formatSize(f.size)}</small></span>`).join('')}</div>`
    : '<div class="empty-small">商家尚未上传证据文件</div>';
  const req = rec.required_evidence || [];
  const sub = rec.evidence_list || [];
  const checklist = (req.length ? req : sub).map((item) => {
    const done = sub.includes(item);
    return `<div class="evidence-item ${done ? 'done' : 'gap'}"><span class="ev-dot">${done ? '✓' : '!'}</span><span>${escapeHtml(item)}</span>${done ? '' : '<span class="mini-tag amber" style="margin-left:auto">待补充</span>'}</div>`;
  }).join('');
  return `<article class="task-card">
    <div class="task-head">
      <div>
        <h3>申诉证据审核 · ${escapeHtml(rec.violation_type || '')} <span class="mini-tag">${escapeHtml(id)}</span></h3>
        <p>${escapeHtml(rec.tenant_id || '')} ${escapeHtml(rec.tenant_name || '')} · ${escapeHtml(rec.merchant_id || '')} ${escapeHtml(rec.shop_name || '')} · 案例 ${escapeHtml(rec.case_id || '')}</p>
      </div>
      <span class="tag amber">证据待审核</span>
    </div>
    <div class="task-body">
      <div class="task-info-grid">
        <div class="task-info"><span>租户 ID</span><b>${escapeHtml(rec.tenant_id || '—')}</b></div>
        <div class="task-info"><span>商家店铺 ID</span><b>${escapeHtml(rec.merchant_id || '—')}</b></div>
        <div class="task-info"><span>违规类型</span><b>${escapeHtml(rec.violation_type || '—')}</b></div>
        <div class="task-info"><span>更新时间</span><b>${escapeHtml(rec.updated_at || '—')}</b></div>
      </div>
      <div class="task-issue warn"><b>原处罚：${escapeHtml(rec.penalty || '')}</b>规则依据：${escapeHtml(rec.rule_basis || '')}；${escapeHtml(rec.description || '')}</div>
      <div><div class="task-section-title">商家上传的证据文件</div>${filesHtml}</div>
      <div><div class="task-section-title">证据清单核对（${req.filter((x) => sub.includes(x)).length} / ${req.length}）</div><div style="display:flex;flex-direction:column;gap:6px">${checklist || '<div class="empty-small">暂无证据要求</div>'}</div></div>
    </div>
    <div class="task-actions">
      <input class="input task-comment" placeholder="审核意见（可选）" />
      <button class="btn success small" data-review-type="appeal" data-review-id="${escapeHtml(id)}" data-review-action="sufficient">✓ 证据充足 · 撤销处罚</button>
      <button class="btn danger small" data-review-type="appeal" data-review-id="${escapeHtml(id)}" data-review-action="insufficient">× 证据不足 · 维持处罚</button>
    </div>
  </article>`;
}

function renderReviewerTasks() {
  const box = $('#reviewer-task-list');
  const tab = state.reviewerTab;
  const items = state.reviewerTasks[tab] || [];
  if (!items.length) {
    const meta = {
      qual: ['暂无待确认资质', '商家提交的资质通过 AI 三轨初筛后会出现在这里；未通过初筛的不会进入审核员队列。'],
      listing: ['暂无低分拍品待复核', '拍品审查得分低于 80 或 AI 结论为转人工 / 驳回时，会自动进入这里等待复核。'],
      appeal: ['暂无申诉证据待审核', '商家在申诉「证据提交」阶段上传证据文件后，会出现在这里等待审核员判断。'],
    }[tab];
    box.innerHTML = `<div class="task-empty"><div class="empty-visual"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.3"><path d="M20 6L9 17l-5-5"/></svg></div><h4>${meta[0]}</h4><p>${meta[1]}</p></div>`;
    return;
  }
  if (tab === 'qual') box.innerHTML = items.map(renderReviewerQualTask).join('');
  else if (tab === 'listing') box.innerHTML = items.map(renderReviewerListingTask).join('');
  else box.innerHTML = items.map(renderReviewerAppealTask).join('');
}

async function handleReviewerAction(btn) {
  if (state.reviewerBusy) return;
  const type = btn.dataset.reviewType;
  const id = btn.dataset.reviewId;
  const action = btn.dataset.reviewAction;
  const actions = btn.closest('.task-actions');
  const comment = $('.task-comment', actions)?.value.trim() || '';
  let endpoint = '';
  if (type === 'qual') endpoint = `/api/qualifications/${encodeURIComponent(id)}/confirm`;
  else if (type === 'listing') endpoint = `/api/reviewer/listings/${encodeURIComponent(id)}/decide`;
  else endpoint = `/api/reviewer/appeals/${encodeURIComponent(id)}/decide`;
  state.reviewerBusy = true;
  const buttons = $$('button', actions);
  buttons.forEach((b) => { b.disabled = true; });
  try {
    await api(endpoint, { method: 'POST', body: { action, comment } });
    const msgMap = {
      'qual:approve': '已确认通过资质审核，类目准入已生效',
      'qual:reject': '已驳回资质审核',
      'listing:approve': '已复核通过，拍品可发布',
      'listing:reject': '已复核驳回该拍品',
      'appeal:sufficient': '证据充足，已撤销违规处罚',
      'appeal:insufficient': '证据不足，维持原处罚',
    };
    toast(msgMap[`${type}:${action}`] || '处理成功', 'success');
    await loadReviewerInbox();
  } catch (err) {
    toast(err.message, 'error');
    buttons.forEach((b) => { b.disabled = false; });
  } finally {
    state.reviewerBusy = false;
  }
}

/* ================= Unified Entry (Orchestrator) ================= */
const UNIFIED_SUGGESTIONS = [
  '你好，你是谁？',
  '滋补营养品需要什么资质？',
  '我要入驻和田玉并发布拍品',
  '我被判虚假宣传，想申诉',
  '今天天气怎么样',
];

const UNIFIED_DIRECT = {
  qa: { query: '滋补营养品需要什么资质？', intent_hint: 'policy_qa' },
  listing: { query: '帮我审查一个拍品', intent_hint: 'listing_review' },
  qualification: { query: '我要提交商家资质审核', intent_hint: 'qualification_audit' },
  appeal: { query: '我想发起违规申诉', intent_hint: 'appeal' },
};

const UNIFIED_MODE_LABELS = {
  rule_intercept: '规则拦截',
  direct: '单 Agent 直达',
  pipeline: 'Pipeline 串联',
  clarify: '需求澄清',
};

function resetUnifiedUI() {
  state.unifiedBusy = false;
  state.unifiedLastResponse = null;
  state.activePipelineId = null;
  state.activePipeline = null;
  const messages = $('#unified-messages');
  if (messages) {
    messages.innerHTML = `<div class="msg assistant">
      <div class="msg-avatar indigo">O</div>
      <div class="msg-body">
        <div class="msg-bubble">您好，我是 EcomGuard 统一治理入口（Orchestrator）。请用自然语言描述您的治理诉求：我会先做规则前置拦截，再通过 LLM 六标签路由把请求分发到规则问答 / 拍品审查 / 资质审核 / 违规申诉，或编排「资质审核 → 拍品审查」Pipeline 串联。</div>
        <div class="msg-tags"><span class="msg-tag">规则拦截</span><span class="msg-tag green">LLM 路由</span><span class="msg-tag amber">单 Agent 直达</span><span class="msg-tag">Pipeline 串联</span></div>
        <div class="msg-meta"><span>Orchestrator</span><span>刚刚</span></div>
      </div>
    </div>`;
  }
  const suggest = $('#unified-suggest');
  if (suggest) {
    suggest.innerHTML = UNIFIED_SUGGESTIONS.map((q) => `<button class="suggest-chip" data-say="${escapeHtml(q)}">${escapeHtml(q)}</button>`).join('');
  }
  const decision = $('#unified-decision');
  if (decision) {
    decision.innerHTML = '<div class="empty-small">发送一条诉求后，这里会显示路由决策、统一请求契约与执行 trace。</div>';
  }
}

function appendUnifiedUser(text) {
  const wrap = document.createElement('div');
  wrap.className = 'msg user';
  wrap.innerHTML = `<div class="msg-avatar user">我</div><div class="msg-body"><div class="msg-bubble">${nl2br(text)}</div><div class="msg-meta"><span>${state.profile?.role === 'reviewer' ? '审核员' : '商家'}</span><span>刚刚</span></div></div>`;
  $('#unified-messages').appendChild(wrap);
  scrollToBottom($('#unified-messages'));
}

function appendUnifiedAssistant(content, opts = {}) {
  const wrap = document.createElement('div');
  wrap.className = 'msg assistant';
  const html = opts.raw ? content : nl2br(escapeHtml(content));
  wrap.innerHTML = `<div class="msg-avatar indigo">O</div><div class="msg-body"><div class="msg-bubble">${html}</div><div class="msg-meta"><span>Orchestrator</span><span>刚刚</span></div></div>`;
  $('#unified-messages').appendChild(wrap);
  scrollToBottom($('#unified-messages'));
}

function pipelineStepIcon(status) {
  return {
    reused: '↺', approved: '✓', pass: '✓', completed: '✓', pending_review: '⏳', waiting_listing: '…',
    pending: '…', failed: '!', rejected: '×', blocked: '!', skipped: '–', needs_input: '?',
  }[status] || '·';
}

function pipelineTagClass(status) {
  return {
    reused: 'green', approved: 'green', pass: 'green', completed: 'green',
    pending_review: 'amber', pending: 'amber', needs_input: 'amber', waiting_listing: 'amber',
    failed: 'red', rejected: 'red', blocked: 'red', skipped: 'purple',
  }[status] || 'purple';
}

function findPipelineById(pid) {
  if (!pid) return null;
  if (state.activePipeline && state.activePipeline.pipeline_id === pid) return state.activePipeline;
  return (state.merchantRecords?.pipelines || []).find((p) => p.pipeline_id === pid) || null;
}

function navigateWithPipelineContext(el) {
  const view = el.dataset.goto;
  const pid = el.dataset.pipelineId || '';
  const cat = el.dataset.pipelineCategory || '';
  if (pid && view === 'qualification') {
    state.qualPipelineId = pid;
    state.qualPipelineCategory = cat;
  }
  if (pid && view === 'listing') {
    state.listingPipelineId = pid;
    state.listingPipelineCategory = cat;
  }
  showView(view);
}

function renderQualPipelineBanner() {
  const banner = $('#qual-pipeline-banner');
  if (!banner) return;
  if (!state.qualPipelineId) {
    banner.classList.add('hidden');
    banner.innerHTML = '';
    return;
  }
  const p = findPipelineById(state.qualPipelineId);
  const cat = state.qualPipelineCategory || (p && p.category) || '';
  const statusText = p ? ` · 当前状态：${escapeHtml(p.status_label || p.status || '')}` : '';
  banner.innerHTML = `<b>Pipeline 串联 · ${escapeHtml(state.qualPipelineId)}</b><span>来自统一入口「资质审核 → 拍品审查」${cat ? ` · 类目：<strong>${escapeHtml(cat)}</strong>` : ''}${statusText}。请先提交资质审核：AI 初筛不通过会立即提示原因；审核员确认通过后可直接继续拍品审查。</span><button class="btn small ghost" data-clear-pipeline="qualification">取消关联</button>`;
  banner.classList.remove('hidden');
}

function applyQualPipelineContext() {
  renderQualPipelineBanner();
  if (!state.qualPipelineId) return;
  const p = findPipelineById(state.qualPipelineId);
  const cat = state.qualPipelineCategory || (p && p.category) || '';
  if (cat && state.categories.includes(cat) && $('#qual-category')) {
    $('#qual-category').value = cat;
    state.qualPipelineCategory = cat;
  }
}

function renderListingPipelineBanner() {
  const banner = $('#listing-pipeline-banner');
  if (!banner) return;
  if (!state.listingPipelineId) {
    banner.classList.add('hidden');
    banner.innerHTML = '';
    return;
  }
  const p = findPipelineById(state.listingPipelineId);
  const cat = state.listingPipelineCategory || (p && p.category) || '';
  banner.innerHTML = `<b>Pipeline 串联 · ${escapeHtml(state.listingPipelineId)}</b><span>资质审核已通过${cat ? ` · 类目：<strong>${escapeHtml(cat)}</strong>` : ''}。请填写拍品资料并提交审查，系统将执行 Pipeline 第二步「拍品审查」。</span><button class="btn small ghost" data-clear-pipeline="listing">取消关联</button>`;
  banner.classList.remove('hidden');
}

function applyListingPipelineContext() {
  renderListingPipelineBanner();
  if (!state.listingPipelineId) return;
  const p = findPipelineById(state.listingPipelineId);
  const cat = state.listingPipelineCategory || (p && p.category) || '';
  if (cat && state.categories.includes(cat) && $('#listing-category')) {
    $('#listing-category').value = cat;
    state.listingPipelineCategory = cat;
  }
}

function renderPipelineCardInner(p) {
  const s1 = p.stage1 || {};
  const s2 = p.stage2 || {};
  const overallTag = p.status === 'completed' ? 'green'
    : (p.status === 'waiting_reviewer' || p.status === 'waiting_listing') ? 'amber'
      : p.status === 'needs_input' ? 'purple'
        : p.status === 'precheck_failed' ? 'amber' : 'red';
  const s1Metrics = [];
  if (s1.qualification_id) s1Metrics.push(`资质编号 ${s1.qualification_id}`);
  if (s1.issues && s1.issues.length) s1Metrics.push(`异常 ${s1.issues.length} 项`);
  if (s1.reused) s1Metrics.push('复用已获批资质');
  const s2Metrics = [];
  if (s2.weighted_score !== undefined) s2Metrics.push(`得分 ${s2.weighted_score}`);
  if (s2.decision_label) s2Metrics.push(`结论 ${s2.decision_label}`);
  if (s2.review_status) s2Metrics.push(s2.review_status === 'pending_reviewer' ? '已转审核员复核' : 'AI 自动通过');
  if (s2.review_id) s2Metrics.push(s2.review_id);
  const pid = escapeHtml(p.pipeline_id || '');
  const cat = escapeHtml(p.category || '');
  let cta = '';
  if (p.status === 'needs_input' || p.status === 'precheck_failed') {
    cta = `<div class="unified-action-row"><button class="btn small primary" data-goto="qualification" data-pipeline-id="${pid}" data-pipeline-category="${cat}">${p.status === 'precheck_failed' ? '修改并重新提交资质' : '前往提交资质'} →</button></div>`;
  } else if (p.status === 'waiting_listing') {
    cta = `<div class="unified-action-row"><button class="btn small primary" data-goto="listing" data-pipeline-id="${pid}" data-pipeline-category="${cat}">继续下一步：拍品审查 →</button></div>`;
  } else if (p.status === 'completed') {
    cta = `<div class="unified-action-row"><button class="btn small" data-goto="mine">查看我的记录 →</button></div>`;
  }
  return `<div class="pipeline-result-head"><b>Pipeline · 资质审核 → 拍品审查</b><span class="pipeline-id">${escapeHtml(p.pipeline_id || '')}</span><span class="tag ${overallTag}">${escapeHtml(p.status_label || p.status || '')}</span></div>
    <div class="pipeline-step ${escapeHtml(s1.status || '')}">
      <span class="pipeline-step-icon">${pipelineStepIcon(s1.status)}</span>
      <div class="pipeline-step-main">
        <div class="pipeline-step-title">Step 1 · 资质审核 <span class="mini-tag">qualification_audit</span><span class="tag ${pipelineTagClass(s1.status)}">${escapeHtml(s1.status_label || '')}</span></div>
        <div class="pipeline-step-desc">${escapeHtml(s1.summary || '')}</div>
        ${s1Metrics.length ? `<div class="pipeline-metrics">${s1Metrics.map((m) => `<span class="pipeline-metric">${escapeHtml(m)}</span>`).join('')}</div>` : ''}
      </div>
    </div>
    <div class="pipeline-arrow">↓</div>
    <div class="pipeline-step ${escapeHtml(s2.status || '')}">
      <span class="pipeline-step-icon">${pipelineStepIcon(s2.status)}</span>
      <div class="pipeline-step-main">
        <div class="pipeline-step-title">Step 2 · 拍品审查 <span class="mini-tag">listing_review</span><span class="tag ${pipelineTagClass(s2.status)}">${escapeHtml(s2.status_label || '')}</span></div>
        <div class="pipeline-step-desc">${escapeHtml(s2.summary || '')}</div>
        ${s2Metrics.length ? `<div class="pipeline-metrics">${s2Metrics.map((m) => `<span class="pipeline-metric">${escapeHtml(m)}</span>`).join('')}</div>` : ''}
      </div>
    </div>
    <div class="pipeline-result-summary">${escapeHtml(p.summary || '')}</div>${cta}`;
}

function renderPipelineCard(p) {
  return `<div class="pipeline-result" data-pipeline-card="${escapeHtml(p.pipeline_id || '')}">${renderPipelineCardInner(p)}</div>`;
}

function updatePipelineCardInDom(p) {
  const el = Array.from(document.querySelectorAll('[data-pipeline-card]')).find((x) => x.dataset.pipelineCard === p.pipeline_id);
  if (el) el.innerHTML = renderPipelineCardInner(p);
}

function renderUnifiedDecision(data) {
  const box = $('#unified-decision');
  if (!box || !data) return;
  const mode = data.mode || 'direct';
  const traceHtml = (data.trace || []).map((t) => `<div class="trace-item ${escapeHtml(t.status || '')}"><b>${escapeHtml(t.node || '')}</b>${escapeHtml(t.detail || '')}</div>`).join('');
  box.innerHTML = `
    <div class="decision-head"><div class="decision-route"><span class="decision-mode ${escapeHtml(mode)}">${escapeHtml(UNIFIED_MODE_LABELS[mode] || mode)}</span><b>${escapeHtml(data.route_label || data.route || '')}</b></div></div>
    <div class="decision-reason">${escapeHtml(data.reason || '')}</div>
    <div class="decision-kv">
      <div><span>request_id</span><b title="${escapeHtml(data.request_id || '')}">${escapeHtml(data.request_id || '—')}</b></div>
      <div><span>route · 置信度</span><b>${escapeHtml(data.route || '—')} · ${Math.round((Number(data.confidence) || 0) * 100)}%</b></div>
      <div><span>mode</span><b>${escapeHtml(mode)}</b></div>
      <div><span>统一契约</span><b>AgentRequest → AgentResponse</b></div>
    </div>
    <div class="decision-section-label">执行 TRACE</div>
    <div class="trace-list">${traceHtml || '<div class="empty-small">暂无 trace</div>'}</div>`;
}

async function initUnifiedView() {
  if (state.unifiedInitialized) return;
  state.unifiedInitialized = true;
  resetUnifiedUI();
  try {
    const data = await api('/api/orchestrator/pipelines');
    const items = data.items || [];
    if (items.length) {
      const p = items[0];
      state.activePipelineId = p.pipeline_id;
      state.activePipeline = p;
      appendUnifiedAssistant(`已从持久化记录恢复最近的 Pipeline（${escapeHtml(p.pipeline_id)}）：<div style="margin-top:8px">${renderPipelineCard(p)}</div>`, { raw: true });
      renderUnifiedDecision({
        request_id: p.request_id || p.pipeline_id,
        route: 'multi_agent',
        route_label: 'Pipeline 串联',
        mode: 'pipeline',
        confidence: 1,
        reason: '从持久化记录恢复最近一次 Pipeline 执行状态',
        trace: p.trace || [],
      });
    }
  } catch (_) { /* 无历史 pipeline 时忽略 */ }
}

function buildUnifiedScenario(scenario) {
  const findListing = (id) => (state.samples?.listing_samples || []).find((s) => s.id === id);
  const slim = (l) => (l ? { title: l.title, category: l.category, price: l.price, description: l.description, qualifications: l.qualifications } : null);
  if (scenario === 'jade_new') {
    return {
      query: '我要入驻和田玉类目并发布拍品',
      intent_hint: 'multi_agent',
      payload: { listing: slim(findListing('jade_ok')), qualification: { sample_id: 'jade_ok', category: '和田玉' } },
    };
  }
  if (scenario === 'food_direct') {
    return {
      query: '滋补营养品资质已通过，直接审查拍品',
      intent_hint: 'multi_agent',
      payload: { listing: slim(findListing('violation')), qualification: { sample_id: 'food_ok', category: '滋补营养品' } },
    };
  }
  if (scenario === 'luxury_fail') {
    return {
      query: '我要入驻奢侈品并发布拍品',
      intent_hint: 'multi_agent',
      payload: { listing: slim(findListing('manual')), qualification: { sample_id: 'luxury_conflict', category: '奢侈品' } },
    };
  }
  return null;
}

async function sendUnified(text, extra = {}) {
  if (state.unifiedBusy) return;
  const query = (text || '').trim();
  const payload = extra.payload || {};
  const intentHint = extra.intent_hint || null;
  if (!query && !payload.listing && !payload.qualification) { toast('请输入治理诉求', 'error'); return; }
  state.unifiedBusy = true;
  const input = $('#unified-input');
  const btn = $('#unified-send');
  if (input) input.disabled = true;
  if (btn) btn.disabled = true;
  if (query) appendUnifiedUser(query);
  const typing = appendTyping($('#unified-messages'), 'indigo', 'O');
  try {
    const data = await api('/api/orchestrator/run', {
      method: 'POST',
      body: { query, intent_hint: intentHint, payload, context: {} },
    });
    typing.remove();
    renderUnifiedResponse(data);
  } catch (err) {
    typing.remove();
    appendUnifiedAssistant('抱歉，统一入口处理失败：' + err.message);
    toast(err.message, 'error');
  } finally {
    state.unifiedBusy = false;
    if (input) { input.disabled = false; input.focus({ preventScroll: true }); }
    if (btn) btn.disabled = false;
  }
}

function renderUnifiedResponse(resp) {
  state.unifiedLastResponse = resp;
  renderUnifiedDecision(resp);
  const modeLabels = UNIFIED_MODE_LABELS;
  let extraHtml = '';
  if (resp.pipeline) {
    const p = resp.pipeline;
    if (p.pipeline_id) {
      state.activePipelineId = p.pipeline_id;
      state.activePipeline = p;
    }
    extraHtml += `<div style="margin-top:10px">${renderPipelineCard(p)}</div>`;
  }
  const res = resp.result || {};
  if (resp.route === 'policy_qa') {
    if (res.source) extraHtml += `<div class="msg-source" style="margin-top:10px">来源：${escapeHtml(res.source)}</div>`;
    if (res.disclaimer) extraHtml += `<div class="msg-source">${escapeHtml(res.disclaimer)}</div>`;
  }
  if (res.status === 'reviewed' && res.result) {
    const r = res.result;
    extraHtml += `<div class="pipeline-metrics" style="margin-top:8px"><span class="pipeline-metric">得分 ${escapeHtml(r.weighted_score)}</span><span class="pipeline-metric">结论 ${escapeHtml(r.decision_label || '')}</span><span class="pipeline-metric">${escapeHtml(r.review_id || '')}</span></div>`;
  }
  if (res.status === 'pending_review') {
    extraHtml += `<div class="pipeline-metrics" style="margin-top:8px"><span class="pipeline-metric">资质编号 ${escapeHtml(res.qualification_id || '')}</span><span class="pipeline-metric">已提交审核员确认</span></div>`;
  }
  if (res.status === 'precheck_failed') {
    extraHtml += `<div class="pipeline-metrics" style="margin-top:8px"><span class="pipeline-metric" style="background:#fff1f2;color:#be123c">AI 初筛未通过 · ${(res.issues || []).length} 项异常</span></div>`;
  }
  const pipelineHasCta = resp.pipeline && ['needs_input', 'precheck_failed', 'waiting_listing', 'completed'].includes(resp.pipeline.status);
  if (resp.action && resp.action.view && !pipelineHasCta) {
    const pidAttr = resp.action.pipeline_id ? ` data-pipeline-id="${escapeHtml(resp.action.pipeline_id)}" data-pipeline-category="${escapeHtml(resp.action.category || '')}"` : '';
    extraHtml += `<div class="unified-action-row"><button class="btn small primary" data-goto="${escapeHtml(resp.action.view)}"${pidAttr}>${escapeHtml(resp.action.label || '前往处理')}</button></div>`;
  }
  if (res.suggestions && res.suggestions.length) {
    extraHtml += `<div class="unified-action-row">${res.suggestions.map((s) => `<button class="suggest-chip" data-unified-say="${escapeHtml(s)}">${escapeHtml(s)}</button>`).join('')}</div>`;
  }
  const tags = [
    `<span class="msg-tag purple">${escapeHtml(modeLabels[resp.mode] || resp.mode)}</span>`,
    `<span class="msg-tag">${escapeHtml(resp.route_label || resp.route || '')}</span>`,
    `<span class="msg-tag green">置信度 ${Math.round((Number(resp.confidence) || 0) * 100)}%</span>`,
  ].join('');
  const wrap = document.createElement('div');
  wrap.className = 'msg assistant';
  wrap.innerHTML = `<div class="msg-avatar indigo">O</div><div class="msg-body"><div class="msg-bubble">${nl2br(resp.reply || '')}${extraHtml}</div><div class="msg-tags">${tags}</div><div class="msg-meta"><span>Orchestrator · ${escapeHtml(resp.request_id || '')}</span><span>刚刚</span></div></div>`;
  $('#unified-messages').appendChild(wrap);
  scrollToBottom($('#unified-messages'));
}

function syncUnifiedFromRecords(data) {
  if (!state.activePipelineId) return;
  const p = (data.pipelines || []).find((x) => x.pipeline_id === state.activePipelineId);
  if (!p) return;
  const old = state.activePipeline || {};
  const oldReviewId = (old.stage2 || {}).review_id || '';
  const newReviewId = (p.stage2 || {}).review_id || '';
  const changed = old.status !== p.status || (old.stage1 || {}).status !== (p.stage1 || {}).status || oldReviewId !== newReviewId;
  if (!changed) return;
  state.activePipeline = p;
  updatePipelineCardInDom(p);
  appendUnifiedAssistant(`Pipeline 状态已更新：${p.status_label || p.status}。${p.summary || ''}`);
  renderUnifiedDecision({
    request_id: p.request_id || p.pipeline_id,
    route: 'multi_agent',
    route_label: 'Pipeline 串联',
    mode: 'pipeline',
    confidence: 1,
    reason: 'Pipeline 在审核员确认资质后自动续跑完成',
    trace: p.trace || [],
  });
}

/* ================= Merchant Mine ================= */
function resetMineUI() {
  ['mine-shop', 'mine-company', 'mine-tenant', 'mine-tenant-id', 'mine-merchant-id', 'mine-approved-count', 'mine-health-score', 'mine-health-note'].forEach((id) => setText(id, '—'));
  setText('mine-cats-count', '0 / 15');
  setText('mine-count-qual', '0');
  setText('mine-count-listing', '0');
  setText('mine-count-appeal', '0');
  setText('mine-updated', '自动同步中');
  const list = $('#mine-record-list'); if (list) list.innerHTML = '';
  const stats = $('#mine-stats'); if (stats) stats.innerHTML = '';
  const cats = $('#mine-cats'); if (cats) cats.innerHTML = '';
}

function syncMineTabs() {
  $$('#mine-tabs .mtab').forEach((btn) => btn.classList.toggle('active', btn.dataset.mtab === state.mineTab));
}

async function loadMineView(opts = {}) {
  if (!state.profile || state.profile.role !== 'merchant') return;
  try {
    const data = await api('/api/merchant/records');
    applyMerchantBaseline(data);
    renderMineView(data);
  } catch (err) {
    if (!opts.silent) toast(err.message, 'error');
  }
}

function renderMineView(data) {
  if (!data) return;
  const p = data.profile || state.profile || {};
  const stats = data.stats || {};
  const health = data.health || {};
  const approvedCats = data.approved_categories || [];
  const allCats = data.all_categories || state.categories || [];

  setText('mine-avatar', String(p.shop_name || p.display_name || '商').slice(0, 1));
  setText('mine-shop', p.shop_name || '—');
  setText('mine-company', p.merchant_name || p.name || '—');
  setText('mine-tenant', `${p.tenant_id || '—'} · ${p.tenant_name || ''}`.trim());
  setText('mine-tenant-id', p.tenant_id || '—');
  setText('mine-merchant-id', p.merchant_id || '—');
  const totalCats = stats.total_categories ?? allCats.length;
  const approvedCount = stats.approved_categories ?? approvedCats.length;
  setText('mine-approved-count', `${approvedCount} / ${totalCats}`);
  const score = Number(health.score || 0);
  setText('mine-health-score', score || '—');
  const fill = $('#mine-health-fill');
  if (fill) {
    fill.style.width = `${Math.max(0, Math.min(100, score))}%`;
    fill.className = score >= 80 ? '' : score >= 65 ? 'mid' : 'low';
  }
  setText('mine-health-note', health.level ? `${health.level} · ${health.note || ''}` : '根据资质与审核记录综合评估');

  const statDefs = [
    { cls: 'indigo', value: stats.listing_count || 0, label: '拍品审查提交', sub: `待复核 ${stats.listing_pending || 0}`, icon: '<path d="M20.6 13.4l-7.2 7.2a2 2 0 01-2.8 0L3 13V3h10l7.6 7.6a2 2 0 010 2.8z"/><circle cx="7.5" cy="7.5" r="1.2"/>' },
    { cls: 'emerald', value: stats.qualification_count || 0, label: '资质审核提交', sub: `待确认 ${stats.qualification_pending || 0}`, icon: '<path d="M12 3l7 3v5c0 4.5-2.8 8.3-7 10-4.2-1.7-7-5.5-7-10V6l7-3z"/><path d="M9.2 12.2l2 2 3.6-4"/>' },
    { cls: 'amber', value: stats.appeal_count || 0, label: '违规申诉提交', sub: `待审核 ${stats.appeal_pending || 0}`, icon: '<path d="M14 2H6a2 2 0 00-2 2v16a2 2 0 002 2h12a2 2 0 002-2V8z"/><path d="M14 2v6h6M8 13h8M8 17h5"/>' },
    { cls: 'rose', value: approvedCount, label: '已获批经营类目', sub: `共 ${totalCats} 类`, icon: '<path d="M20 6L9 17l-5-5"/>' },
  ];
  const statsBox = $('#mine-stats');
  if (statsBox) {
    statsBox.innerHTML = statDefs.map((s) => `<div class="mine-stat">
      <span class="mine-stat-icon ${s.cls}"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">${s.icon}</svg></span>
      <div class="mine-stat-info"><b>${s.value}</b><span>${s.label}<em>${s.sub}</em></span></div>
    </div>`).join('');
  }

  const approvedMap = new Map(approvedCats.map((x) => [x.category, x]));
  setText('mine-cats-count', `${approvedCount} / ${totalCats}`);
  const catsBox = $('#mine-cats');
  if (catsBox) {
    catsBox.innerHTML = allCats.map((c) => {
      const a = approvedMap.get(c);
      return `<span class="mine-cat ${a ? 'approved' : ''}" title="${a ? `通过于 ${escapeHtml(a.approved_at || '')}` : '尚未通过该类目资质审核'}">${escapeHtml(c)}</span>`;
    }).join('');
  }

  setText('mine-count-qual', (data.qualifications || []).length);
  setText('mine-count-listing', (data.listings || []).length);
  setText('mine-count-appeal', (data.appeals || []).length);
  syncMineTabs();
  renderMineRecords();
  setText('mine-updated', `最近同步 ${new Date().toLocaleTimeString('zh-CN', { hour12: false })}`);
}

function renderMineRecords() {
  const box = $('#mine-record-list');
  const data = state.merchantRecords;
  if (!box || !data) return;
  const tab = state.mineTab;
  if (tab === 'qualification') box.innerHTML = renderMineQualRecords(data.qualifications || []);
  else if (tab === 'listing') box.innerHTML = renderMineListingRecords(data.listings || []);
  else box.innerHTML = renderMineAppealRecords(data.appeals || []);
}

function recordEmpty(title, desc) {
  return `<div class="record-empty"><h4>${escapeHtml(title)}</h4><p>${escapeHtml(desc)}</p></div>`;
}

function renderMineQualRecords(items) {
  if (!items.length) return recordEmpty('暂无资质审核记录', '前往「资质审核」提交营业执照、许可证、授权书等资料，AI 初筛通过后由审核员确认。');
  const views = {
    precheck_failed: { label: 'AI 初筛未通过', tag: 'red', icon: '!', cls: 'red' },
    pending_review: { label: '待审核员确认', tag: 'amber', icon: '⏳', cls: 'amber' },
    approved: { label: '审核通过', tag: 'green', icon: '✓', cls: 'green' },
    rejected: { label: '审核驳回', tag: 'red', icon: '×', cls: 'red' },
  };
  return items.map((q) => {
    const v = views[q.status] || { label: q.status || '—', tag: 'purple', icon: '·', cls: 'purple' };
    const files = Object.values(q.files || {});
    const issues = (q.issues || []).slice(0, 4).map((i) => `<div class="record-issue">${escapeHtml(i.name || '')}：${escapeHtml(i.detail || '')}</div>`).join('');
    const comment = q.reviewer_decision?.comment
      ? `<div class="record-comment">审核意见${q.reviewer_decision.reviewer ? `（${escapeHtml(q.reviewer_decision.reviewer)}）` : ''}：${escapeHtml(q.reviewer_decision.comment)}</div>` : '';
    const desc = q.final_summary || q.summary || '';
    return `<div class="record-card">
      <span class="record-icon ${v.cls}">${v.icon}</span>
      <div class="record-main">
        <div class="record-head">
          <div class="record-title"><b>资质审核 · ${escapeHtml(q.category || '')}</b><span class="tag ${v.tag}">${v.label}</span><span class="mini-tag">${escapeHtml(q.qualification_id || '')}</span>${q.source === 'pipeline' ? '<span class="mini-tag amber">Pipeline</span>' : q.source === 'orchestrator' ? '<span class="mini-tag purple">统一入口</span>' : ''}</div>
          <span class="record-time">${escapeHtml(q.submitted_at || '')}</span>
        </div>
        <div class="record-sub">商家主体：${escapeHtml(q.merchant_name || '—')} · 上传文件 ${files.length} 个${q.reviewed_at ? ` · 审核完成 ${escapeHtml(q.reviewed_at)}` : ''}</div>
        <div class="record-desc">${escapeHtml(desc)}</div>
        ${comment}
        ${files.length ? `<div class="record-files">${files.map((f) => `<span class="doc-chip">${escapeHtml(f.doc || '')}<small>${escapeHtml(f.name || '')}${f.sample ? ' · 样例' : ''}</small></span>`).join('')}</div>` : ''}
        ${issues ? `<div class="record-issue-list">${issues}</div>` : ''}
      </div>
    </div>`;
  }).join('');
}

function renderMineListingRecords(items) {
  if (!items.length) return recordEmpty('暂无拍品审查记录', '前往「拍品审查」提交拍品资料，系统会生成六维合规评分；低分拍品由审核员复核后结果会同步到这里。');
  return items.map((l) => {
    let v;
    if (l.review_status === 'reviewed') {
      const ok = (l.reviewer_decision?.action || (l.decision === 'pass' ? 'approve' : 'reject')) === 'approve';
      v = ok ? { label: '审核通过', tag: 'green', icon: '✓', cls: 'green' } : { label: '审核驳回', tag: 'red', icon: '×', cls: 'red' };
    } else if (l.review_status === 'pending_reviewer') {
      v = { label: '待审核员复核', tag: 'amber', icon: '⏳', cls: 'amber' };
    } else {
      v = { label: 'AI 自动通过', tag: 'green', icon: '✓', cls: 'green' };
    }
    const aiLabel = l.ai_decision_label || { pass: '通过', manual: '转人工', reject: '驳回' }[l.ai_decision || l.decision] || '';
    const comment = l.reviewer_decision?.comment ? `<div class="record-comment">审核意见（${escapeHtml(l.reviewer_decision.reviewer || '平台审核员')}）：${escapeHtml(l.reviewer_decision.comment)}</div>` : '';
    const listing = l.listing || {};
    return `<div class="record-card">
      <span class="record-icon ${v.cls}">${v.icon}</span>
      <div class="record-main">
        <div class="record-head">
          <div class="record-title"><b>拍品审查 · ${escapeHtml(listing.title || '—')}</b><span class="tag ${v.tag}">${v.label}</span><span class="mini-tag">${escapeHtml(l.review_id || '')}</span>${l.source === 'pipeline' ? '<span class="mini-tag amber">Pipeline</span>' : l.source === 'orchestrator' ? '<span class="mini-tag purple">统一入口</span>' : ''}</div>
          <span class="record-time">${escapeHtml(l.submitted_at || '')}</span>
        </div>
        <div class="record-sub">类目：${escapeHtml(listing.category || '—')} · 价格 ¥${escapeHtml(listing.price ?? '—')} · 六维加权 ${escapeHtml(l.weighted_score ?? '—')} 分 · 发现 ${(l.issues || []).length} 项问题</div>
        <div class="record-desc">${escapeHtml(l.summary || '')}</div>
        ${comment}
      </div>
    </div>`;
  }).join('');
}

function renderMineAppealRecords(items) {
  if (!items.length) return recordEmpty('暂无违规申诉记录', '若收到违规处罚，可在「违规申诉」中发起五阶段申诉；上传的证据由审核员审核，证据充足可撤销处罚。');
  return items.map((a) => {
    let v;
    if (a.review_status === 'reviewed') {
      v = a.penalty_revoked
        ? { label: '证据充足 · 已撤销处罚', tag: 'green', icon: '✓', cls: 'green' }
        : { label: '证据不足 · 维持处罚', tag: 'red', icon: '×', cls: 'red' };
    } else if (a.review_status === 'pending_review') {
      v = { label: '证据待审核', tag: 'amber', icon: '⏳', cls: 'amber' };
    } else {
      v = { label: '申诉进行中', tag: 'purple', icon: 'A', cls: 'purple' };
    }
    const files = a.evidence_files || [];
    const comment = a.reviewer_decision?.comment ? `<div class="record-comment">审核意见（${escapeHtml(a.reviewer_decision.reviewer || '平台审核员')}）：${escapeHtml(a.reviewer_decision.comment)}</div>` : '';
    const resultLine = a.review_result ? `<div class="record-comment">审核结果：${escapeHtml(a.review_result)}</div>` : '';
    return `<div class="record-card">
      <span class="record-icon ${v.cls}">${v.icon}</span>
      <div class="record-main">
        <div class="record-head">
          <div class="record-title"><b>违规申诉 · ${escapeHtml(a.violation_type || '—')}</b><span class="tag ${v.tag}">${v.label}</span><span class="mini-tag">${escapeHtml(a.appeal_id || '')}</span></div>
          <span class="record-time">${escapeHtml(a.updated_at || '')}</span>
        </div>
        <div class="record-sub">案例 ${escapeHtml(a.case_id || '—')} · 当前阶段 ${escapeHtml(a.stage || '—')} · 证据文件 ${files.length} 个</div>
        <div class="record-desc">${escapeHtml(a.penalty || '')} ｜ 依据：${escapeHtml(a.rule_basis || '')}</div>
        ${resultLine}${comment}
      </div>
    </div>`;
  }).join('');
}

/* ================= Auto Refresh (Polling) ================= */
const POLL_INTERVAL = 3000;

function startPolling() {
  stopPolling();
  state.pollTimer = setInterval(pollTick, POLL_INTERVAL);
}

function stopPolling() {
  if (state.pollTimer) {
    clearInterval(state.pollTimer);
    state.pollTimer = null;
  }
}

function currentView() {
  const active = $('.view.active');
  return active ? active.id.replace(/^view-/, '') : '';
}

async function primePollingBaseline() {
  if (!state.profile) return;
  try {
    if (state.profile.role === 'reviewer') {
      const data = await api('/api/reviewer/counters');
      state.reviewerSignature = data.pending_signature;
      state.reviewerPendingTotal = data.pending_total;
      updateReviewerStatsUI(data);
    } else if (state.profile.role === 'merchant') {
      const data = await api('/api/merchant/records');
      applyMerchantBaseline(data);
    }
  } catch (_) { /* 静默失败，下一轮轮询重试 */ }
}

async function pollTick() {
  if (!state.profile || state.pollBusy || document.hidden) return;
  state.pollBusy = true;
  try {
    if (state.profile.role === 'reviewer') await pollReviewer();
    else if (state.profile.role === 'merchant') await pollMerchant();
  } catch (err) {
    if (err.status !== 401) console.warn('poll failed', err);
  } finally {
    state.pollBusy = false;
  }
}

async function pollReviewer() {
  const data = await api('/api/reviewer/counters');
  const view = currentView();
  const prevSig = state.reviewerSignature;
  const prevPending = state.reviewerPendingTotal || 0;
  const changed = prevSig !== null && data.pending_signature !== prevSig;
  const increased = (data.pending_total || 0) > prevPending;
  state.reviewerSignature = data.pending_signature;
  state.reviewerPendingTotal = data.pending_total;
  updateReviewerStatsUI(data);
  if (!changed) return;
  if (increased) toast('收到新的审核待办，已自动刷新', 'success');
  if (view === 'reviewer-overview') await loadReviewerOverview({ silent: true });
  else if (view === 'reviewer-inbox') await loadReviewerInbox({ silent: true });
}

function buildMerchantStatuses(data) {
  const map = {};
  (data?.qualifications || []).forEach((q) => { map[`q:${q.qualification_id}`] = q.status || ''; });
  (data?.listings || []).forEach((l) => {
    map[`l:${l.review_id}`] = `${l.review_status || ''}:${l.reviewer_decision?.action || ''}:${l.decision || ''}`;
  });
  (data?.appeals || []).forEach((a) => {
    map[`a:${a.appeal_id}`] = `${a.review_status || ''}:${a.penalty_revoked ? 'revoked' : 'kept'}:${a.review_result || ''}`;
  });
  (data?.pipelines || []).forEach((p) => {
    map[`p:${p.pipeline_id}`] = `${p.status || ''}:${(p.stage1 || {}).status || ''}:${(p.stage2 || {}).status || ''}:${(p.stage2 || {}).review_id || ''}`;
  });
  return map;
}

function applyMerchantBaseline(data) {
  state.merchantRecords = data;
  state.merchantSignature = data.signature;
  state.merchantStatuses = buildMerchantStatuses(data);
}

function merchantTransitions(oldMap, newMap, data) {
  const msgs = [];
  for (const [key, val] of Object.entries(newMap)) {
    const old = oldMap[key];
    if (key.startsWith('q:') && old === 'pending_review' && (val === 'approved' || val === 'rejected')) {
      const rec = (data.qualifications || []).find((q) => `q:${q.qualification_id}` === key);
      msgs.push(`资质审核${val === 'approved' ? '已通过' : '被驳回'}：${rec?.category || ''}${rec?.reviewer_decision?.comment ? `（${rec.reviewer_decision.comment}）` : ''}`);
    }
    if (key.startsWith('l:') && old && old.startsWith('pending_reviewer:') && val.startsWith('reviewed:')) {
      const rec = (data.listings || []).find((l) => `l:${l.review_id}` === key);
      const act = rec?.reviewer_decision?.action;
      msgs.push(`拍品复核${act === 'approve' ? '通过' : '驳回'}：${rec?.listing?.title || rec?.review_id || ''}`);
    }
    if (key.startsWith('a:') && old && !old.startsWith('reviewed:') && val.startsWith('reviewed:')) {
      const rec = (data.appeals || []).find((a) => `a:${a.appeal_id}` === key);
      msgs.push(rec?.penalty_revoked ? '申诉审核完成：证据充足，已撤销违规处罚' : '申诉审核完成：证据不足，维持原处罚');
    }
    if (key.startsWith('p:') && old && old.startsWith('waiting_reviewer:') && !val.startsWith('waiting_reviewer:')) {
      const rec = (data.pipelines || []).find((p) => `p:${p.pipeline_id}` === key);
      if (val.startsWith('completed:')) {
        msgs.push(`Pipeline 自动续跑完成：拍品审查「${rec?.stage2?.decision_label || '完成'}」`);
      } else if (val.startsWith('waiting_listing:')) {
        msgs.push('Pipeline 资质审核已通过，请继续下一步：拍品审查');
      } else {
        msgs.push(`Pipeline 已中止：${rec?.summary || ''}`);
      }
    }
  }
  return msgs;
}

function syncListingFromRecords(data) {
  if (!state.listingReviewId) return;
  const rec = (data.listings || []).find((l) => l.review_id === state.listingReviewId);
  if (!rec) return;
  renderListingResult(rec);
}

async function pollMerchant() {
  const data = await api('/api/merchant/records');
  const view = currentView();
  if (state.merchantSignature === null) {
    applyMerchantBaseline(data);
    if (view === 'mine') renderMineView(data);
    return;
  }
  if (data.signature === state.merchantSignature) return;
  const oldMap = state.merchantStatuses || {};
  const newMap = buildMerchantStatuses(data);
  const transitions = merchantTransitions(oldMap, newMap, data);
  state.merchantRecords = data;
  state.merchantSignature = data.signature;
  state.merchantStatuses = newMap;
  transitions.forEach((msg) => toast(msg, 'success'));
  if (view !== 'unified' && state.activePipelineId) {
    const p = (data.pipelines || []).find((x) => x.pipeline_id === state.activePipelineId);
    if (p) {
      const oldP = state.activePipeline || {};
      const changedP = oldP.status !== p.status
        || (oldP.stage1 || {}).status !== (p.stage1 || {}).status
        || (oldP.stage2 || {}).status !== (p.stage2 || {}).status
        || ((oldP.stage2 || {}).review_id || '') !== ((p.stage2 || {}).review_id || '');
      if (changedP) {
        state.activePipeline = p;
        updatePipelineCardInDom(p);
      }
    }
  }
  if (view === 'mine') renderMineView(data);
  else if (view === 'unified') syncUnifiedFromRecords(data);
  else if (view === 'qualification') await loadMerchantQualifications({ silent: true });
  else if (view === 'appeal') syncAppealFromRecords(data);
  else if (view === 'listing') syncListingFromRecords(data);
  else if (view === 'overview') loadOverview({ silent: true });
}

/* ================= Samples / init ================= */
async function loadSamples() {
  try {
    const data = await api('/api/samples');
    state.samples = data;
    state.categories = data.categories || [];
    populateCategorySelect($('#listing-category'));
    populateCategorySelect($('#qual-category'));
    if ($('#listing-category') && !$('#listing-category').value) $('#listing-category').value = '';
    renderListingSamples();
    renderQualSamples();
    // 申诉案例初始化（真正恢复会话在进入视图时做）
    const cases = data.appeal_cases || [];
    const sel = $('#appeal-case-select');
    if (cases.length) {
      populateAppealSelect(cases);
      renderAppealCase(getSelectedAppealCase());
    } else {
      if (sel) sel.innerHTML = '<option value="">暂无违规案例</option>';
      renderAppealCase(null);
    }
  } catch (err) {
    toast(err.message, 'error');
  }
}

function bindEvents() {
  bindNav();
  bindLoginEvents();
  $('#logout-btn').addEventListener('click', logout);

  // Unified entry (Orchestrator)
  $('#unified-send').addEventListener('click', () => sendUnified($('#unified-input').value));
  $('#unified-input').addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); sendUnified($('#unified-input').value); } });
  $('#unified-suggest').addEventListener('click', (e) => {
    const btn = e.target.closest('[data-say]');
    if (!btn) return;
    const input = $('#unified-input');
    if (input) input.value = '';
    sendUnified(btn.dataset.say);
  });
  $('#unified-messages').addEventListener('click', (e) => {
    const say = e.target.closest('[data-unified-say]');
    if (say) { sendUnified(say.dataset.unifiedSay); return; }
    const go = e.target.closest('[data-goto]');
    if (go) navigateWithPipelineContext(go);
  });
  $$('[data-direct]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const conf = UNIFIED_DIRECT[btn.dataset.direct];
      if (conf) sendUnified(conf.query, { intent_hint: conf.intent_hint });
    });
  });
  $('#unified-pipeline-scenarios').addEventListener('click', (e) => {
    const btn = e.target.closest('[data-scenario]');
    if (!btn) return;
    const conf = buildUnifiedScenario(btn.dataset.scenario);
    if (conf) sendUnified(conf.query, { intent_hint: conf.intent_hint, payload: conf.payload });
  });

  // QA
  $('#qa-send').addEventListener('click', () => sendQa($('#qa-input').value));
  $('#qa-input').addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); sendQa($('#qa-input').value); } });

  // Listing
  $('#listing-submit').addEventListener('click', submitListing);

  // Qualification uploads
  $('#qual-uploads').addEventListener('change', (e) => {
    const inp = e.target.closest('input[type="file"]');
    if (!inp) return;
    const slot = inp.closest('.upload-slot');
    const doc = inp.dataset.doc;
    const file = inp.files && inp.files[0];
    if (file) {
      state.qualDemoDocs.delete(doc);
      slot.classList.add('has-file');
      const em = $('em[data-file-for]', slot);
      if (em) em.textContent = file.name;
    } else {
      slot.classList.remove('has-file');
      const em = $('em[data-file-for]', slot);
      if (em) em.textContent = demoFallbackText(doc);
    }
  });
  $('#qual-submit').addEventListener('click', submitQualification);
  $('#qual-pipeline-banner').addEventListener('click', (e) => {
    if (!e.target.closest('[data-clear-pipeline]')) return;
    state.qualPipelineId = null;
    state.qualPipelineCategory = '';
    renderQualPipelineBanner();
  });
  $('#qual-result-body').addEventListener('click', (e) => {
    const go = e.target.closest('[data-goto]');
    if (go) navigateWithPipelineContext(go);
  });
  $('#listing-pipeline-banner').addEventListener('click', (e) => {
    if (!e.target.closest('[data-clear-pipeline]')) return;
    state.listingPipelineId = null;
    state.listingPipelineCategory = '';
    renderListingPipelineBanner();
  });

  // Appeal
  $('#appeal-start').addEventListener('click', startAppeal);
  $('#appeal-send').addEventListener('click', () => sendAppeal($('#appeal-input').value));
  $('#appeal-input').addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); sendAppeal($('#appeal-input').value); } });
  $('#appeal-case-select').addEventListener('change', () => {
    if (state.appealBusy) return;
    resetAppealConversation();
    renderAppealCase(getSelectedAppealCase());
  });
  $('#appeal-upload-card').addEventListener('change', (e) => {
    const inp = e.target.closest('input[type="file"]');
    if (!inp) return;
    const slot = inp.closest('.upload-slot');
    const doc = inp.dataset.evidenceDoc;
    const file = inp.files && inp.files[0];
    slot.classList.toggle('has-file', !!file);
    const em = $('em[data-evidence-file-for]', slot);
    if (em) em.textContent = file ? file.name : '点击上传';
  });
  $('#appeal-evidence-upload-btn').addEventListener('click', uploadAppealEvidence);

  // Mine
  $('#mine-tabs').addEventListener('click', (e) => {
    const btn = e.target.closest('.mtab');
    if (!btn) return;
    state.mineTab = btn.dataset.mtab;
    syncMineTabs();
    renderMineRecords();
  });

  // Reviewer
  $('#reviewer-tabs').addEventListener('click', (e) => {
    const btn = e.target.closest('.rtab');
    if (!btn) return;
    state.reviewerTab = btn.dataset.rtab;
    syncReviewerTabs();
    loadReviewerInbox();
  });
  $('#reviewer-task-list').addEventListener('click', (e) => {
    const btn = e.target.closest('[data-review-action]');
    if (btn) handleReviewerAction(btn);
  });
  $('#reviewer-pending-summary').addEventListener('click', (e) => {
    const row = e.target.closest('[data-pending-tab]');
    if (!row) return;
    state.reviewerTab = row.dataset.pendingTab;
    syncReviewerTabs();
    showView('reviewer-inbox');
  });
  $('#go-reviewer-inbox').addEventListener('click', () => {
    state.reviewerTab = state.reviewerTab || 'qual';
    syncReviewerTabs();
    showView('reviewer-inbox');
  });
}

function demoFallbackText(doc) {
  return state.qualDemoDocs.has(doc) ? `${doc}_样例.pdf` : '点击上传';
}

async function init() {
  bindEvents();
  if (state.sessionId) {
    try {
      const data = await api('/api/me', { skipAuthRedirect: true });
      await enterApp(data.profile);
      return;
    } catch (_) {
      state.sessionId = '';
      localStorage.removeItem(SESSION_KEY);
    }
  }
  await showLogin();
}

document.addEventListener('DOMContentLoaded', init);
