'use strict';
const $ = (sel, root = document) => root.querySelector(sel);
const css = name => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
const series = i => css(`--series-${i}`);
const fmt = new Intl.NumberFormat('ru-RU');
const num = v => v === null || v === undefined ? '—' : fmt.format(Math.round(v));
const pct = v => v === null || v === undefined ? '—' : `${(v * 100).toFixed(1)}%`;
const pos = v => v === null || v === undefined ? '—' : v.toFixed(1);
const charts = new Map();
// Overview card order: every option sorts descending.
const SORTS = {
  clicks: p => p.totals.clicks,
  impressions: p => p.totals.impressions,
  domains: p => p.links?.domain_count,
  indexed: p => p.index?.indexed,
};
let savedSort = null;
try { savedSort = localStorage.getItem('ov-sort'); } catch {}
const state = {sort: SORTS[savedSort] ? savedSort : 'clicks', days: 7, segment: '', dim: 'countries', metric: 'clicks', pick: null, lsort: {key: 'links', dir: -1}, lfilter: '', llost: true};

async function api(path, options) {
  const response = await fetch(path, options);
  if (!response.ok) throw new Error(`${response.status} ${await response.text()}`);
  return response.json();
}
function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === 'class') node.className = v; else if (k === 'text') node.textContent = v;
    else if (k.startsWith('on')) node.addEventListener(k.slice(2), v); else node.setAttribute(k, v);
  }
  for (const child of children) if (child !== null && child !== undefined) node.append(child);
  return node;
}
function delta(current, previous, invert = false) {
  if (!previous || current === null || current === undefined) return null;
  const change = (current - previous) / previous;
  if (!Number.isFinite(change) || Math.abs(change) < 0.0005) return el('span', {class: 'delta', text: '0%'});
  const good = invert ? change < 0 : change > 0;
  return el('span', {class: `delta ${good ? 'up' : 'down'}`, text: `${change > 0 ? '+' : ''}${(change * 100).toFixed(1)}%`});
}
function kpi(label, value, deltaNode) {
  return el('div', {class: 'kpi'}, el('span', {text: label}), el('b', {}, value, deltaNode));
}
function table(columns, rows) {
  if (!rows.length) return el('div', {class: 'empty', text: 'Нет данных'});
  const head = el('tr', {}, ...columns.map(c => el('th', {class: c.num ? 'num' : '', text: c.label})));
  const body = rows.map(r => el('tr', {}, ...columns.map(c => {
    const value = c.render ? c.render(r) : r[c.key];
    return el('td', {class: c.num ? 'num' : (c.wide ? 'key' : '')}, value instanceof Node ? value : String(value ?? '—'));
  })));
  return el('table', {}, el('thead', {}, head), el('tbody', {}, ...body));
}
function shortDay(day) { const [y, m, d] = day.split('-'); return `${d}.${m}`; }
const ICONS = {
  perf: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 3v18h18"/><path d="m7 15 4-4 3 3 6-6"/></svg>',
  links: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M10 13a5 5 0 0 0 7.5.5l3-3a5 5 0 0 0-7-7l-1.7 1.7"/><path d="M14 11a5 5 0 0 0-7.5-.5l-3 3a5 5 0 0 0 7 7l1.7-1.7"/></svg>',
  index: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9z"/><path d="M14 3v6h6"/><path d="m9 15 2 2 4-4"/></svg>',
};
// Card metric icons (stroke style, same as ICONS).
const METRIC_ICONS = {
  clicks: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m9 9 5 12 1.8-5.2L21 14Z"/><path d="M7.2 2.2 8 5.1"/><path d="m5.1 8-2.9-.8"/><path d="M14 4.1 12 6"/><path d="m6 12-1.9 2"/></svg>',
  impressions: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12Z"/><circle cx="12" cy="12" r="3"/></svg>',
  domains: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10"/><path d="M2 12h20"/><path d="M12 2a15 15 0 0 1 0 20 15 15 0 0 1 0-20Z"/></svg>',
  indexed: ICONS.index,
};
// A tile is also the way into its section of the project (clicks/impressions → perf, domains → links, indexed → index).
function metricTile(kind, label, value, badge, hint, href) {
  const ico = el('span', {class: 'm-ico', 'aria-hidden': 'true'});
  ico.innerHTML = METRIC_ICONS[kind];
  return el(href ? 'a' : 'div', {class: `m-tile m-${kind}`, title: hint || label, ...(href ? {href} : {})},
    el('div', {class: 'm-head'}, ico, el('span', {class: 'm-label', text: label})),
    el('b', {class: 'm-value', text: value}),
    el('div', {class: 'm-delta'}, badge || '\u00a0'));
}
const TABS = {perf: 'Эффективность', links: 'Ссылки', index: 'Индексирование'};
function icon(name) { const span = el('span', {class: 'ico', 'aria-hidden': 'true'}); span.innerHTML = ICONS[name]; return span; }
const GSC_PAGES = {perf: 'performance/search-analytics', links: 'links', index: 'index'};
function gscUrl(tab, resource, extra = '') {
  return resource ? `https://search.google.com/search-console/${GSC_PAGES[tab] || tab}?resource_id=${encodeURIComponent(resource)}${extra}` : null;
}
function setGsc(link, url, text = 'Открыть в Search Console ↗') {
  link.hidden = !url;
  if (url) { link.href = url; link.textContent = text; }
}

function lineChart(id, labels, datasets, options = {}) {
  charts.get(id)?.destroy();
  const canvas = document.getElementById(id);
  if (!canvas) return;
  const text = css('--text-secondary'), grid = css('--grid');
  const chart = new Chart(canvas, {
    type: 'line',
    data: {labels, datasets: datasets.map(d => ({
      borderWidth: 2, pointRadius: 0, pointHoverRadius: 5, tension: options.tension ?? 0.25, fill: false, spanGaps: true,
      backgroundColor: d.borderColor, ...d}))},
    options: {
      responsive: true, maintainAspectRatio: false, animation: false,
      interaction: {mode: 'index', intersect: false},
      plugins: {
        legend: {display: datasets.length > 1, position: 'bottom', labels: {color: text, boxWidth: 12, boxHeight: 2}},
        tooltip: {callbacks: {label: ctx => `${ctx.dataset.label}: ${ctx.parsed.y === null ? '—' : fmt.format(ctx.parsed.y)}`}},
      },
      scales: {
        x: {ticks: {color: text, maxRotation: 0, autoSkipPadding: 16, callback(v) { return shortDay(this.getLabelForValue(v)); }}, grid: {display: false}},
        y: {beginAtZero: options.zero ?? true, ticks: {color: text, precision: 0, callback: v => fmt.format(v)}, grid: {color: grid}, border: {display: false}},
      },
    },
  });
  charts.set(id, chart);
}

// ---------- overview ----------
// Referring domains first seen in the project's latest links update (same rule as the green "new" chip).
function newDomains(info) {
  if (!info) return null;
  const when = info.day ? ` (впервые замечены ${shortDay(info.day)})` : '';
  return el('span', {class: `gain${info.count ? ' up' : ''}`, text: `+${num(info.count)}`,
    title: info.count ? `Новых доменов-доноров в последнем апдейте ссылок${when}` : 'В последнем апдейте ссылок новых доменов-доноров нет'});
}

async function renderOverview() {
  const view = $('#view');
  view.replaceChildren($('#tpl-overview').content.cloneNode(true));
  $('#ov-days').value = String(state.days);
  $('#ov-days').addEventListener('change', e => { state.days = Number(e.target.value); renderOverview(); });
  $('#ov-sort').value = state.sort;
  const status = await api('/api/status');
  if (!status.google_connected) {
    $('#setup').append(el('div', {class: 'setup'},
      el('b', {text: 'Google не подключён. '}),
      status.client_secret ? 'Выполните ' : 'Положите client_secret.json в папку данных и выполните ',
      el('code', {text: 'python -m seo_dashboard auth'}),
      ', затем нажмите «Обновить из API». Папка данных: ', el('code', {text: status.data_dir})));
  }
  const projects = await projectList();
  const cards = $('#cards');
  const draw = filter => {
    cards.replaceChildren();
    const list = projects.filter(p => p.domain.includes(filter.toLowerCase()));
    if (!list.length) cards.append(el('div', {class: 'empty', text: projects.length ? 'Ничего не найдено' : 'Проектов пока нет. Подключите Google или загрузите данные из расширения.'}));
    const metric = SORTS[state.sort] || SORTS.clicks;
    // Descending; projects without the value (no links / index data yet) go last, ties fall back to clicks.
    list.sort((a, b) => (metric(b) ?? -1) - (metric(a) ?? -1) || b.totals.clicks - a.totals.clicks);
    for (const p of list) {
      const minis = [['clicks', 'Клики', 1], ['impressions', 'Показы', 2]].map(([key, label, color]) => ({key, label, color, canvas: el('canvas')}));
      const card = el('div', {class: 'card', onclick: e => { if (!e.target.closest('a')) location.hash = `#/p/${p.id}/perf`; }},
        el('h3', {}, el('a', {href: `#/p/${p.id}/perf`, text: p.domain, title: p.domain}), p.last_update ? el('span', {class: 'pill hot', text: `🔗 апдейт ${shortDay(p.last_update)}`}) : null),
        el('div', {class: 'props', title: p.segments.join(', '), text: p.segments.length ? `поддомены: ${p.segments.join(', ')}` : '\u00a0'}),
        el('div', {class: 'm-grid'},
          metricTile('clicks', 'клики', num(p.totals.clicks), delta(p.totals.clicks, p.previous.clicks), 'Клики — открыть «Эффективность»', `#/p/${p.id}/perf`),
          metricTile('impressions', 'показы', num(p.totals.impressions), delta(p.totals.impressions, p.previous.impressions), 'Показы — открыть «Эффективность»', `#/p/${p.id}/perf`),
          metricTile('domains', 'домены', num(p.links?.domain_count), newDomains(p.new_domains), 'Домены-доноры — открыть «Ссылки»', `#/p/${p.id}/links`),
          metricTile('indexed', 'в индексе', num(p.index?.indexed), null, 'Страницы в индексе — открыть «Индексирование»', `#/p/${p.id}/index`)),
        el('div', {class: 'minis'}, ...minis.map(m => el('div', {class: 'mini'}, el('span', {text: m.label}), el('div', {class: 'canvas'}, m.canvas)))));
      cards.append(card);
      for (const m of minis) miniChart(m.canvas, p.daily || [], m.key, series(m.color));
    }
  };
  $('#ov-search').addEventListener('input', e => draw(e.target.value));
  $('#ov-sort').addEventListener('change', e => {
    state.sort = e.target.value;
    try { localStorage.setItem('ov-sort', state.sort); } catch {}
    draw($('#ov-search').value);
  });
  draw('');
}

// Card mini chart: one metric per day. On short periods (<= 14 days) every day gets a point and a tiny value above it.
const valueLabels = {
  id: 'valueLabels',
  afterDatasetsDraw(chart, _, opts) {
    if (!opts.show) return;
    const {ctx} = chart;
    const meta = chart.getDatasetMeta(0);
    ctx.save();
    ctx.font = '9px system-ui, sans-serif';
    ctx.fillStyle = css('--text-secondary');
    ctx.textBaseline = 'bottom';
    // Right to left, so the latest day always keeps its value; a label that would touch its right neighbour is skipped.
    let nextLeft = Infinity;
    for (let i = meta.data.length - 1; i >= 0; i--) {
      const v = chart.data.datasets[0].data[i];
      if (v == null) continue;
      const pt = meta.data[i];
      const text = compact(v);
      const w = ctx.measureText(text).width;
      const x = Math.max(1, Math.min(pt.x - w / 2, chart.width - 1 - w)); // keep the whole label inside the canvas
      if (x + w > nextLeft - 4) continue;
      ctx.fillText(text, x, Math.max(10, pt.y - 4));
      nextLeft = x;
    }
    ctx.restore();
  },
};
function compact(v) {
  if (v >= 10000) return (v / 1000).toFixed(v >= 100000 ? 0 : 1).replace('.', ',') + 'k';
  return num(v);
}
function miniChart(canvas, daily, key, color) {
  const short = daily.length <= 14;
  return new Chart(canvas, {
    type: 'line',
    data: {labels: daily.map(d => d.day), datasets: [{data: daily.map(d => d[key]), borderColor: color, backgroundColor: color, borderWidth: 1.5,
      pointRadius: short ? 2.5 : 0, pointBorderWidth: 0, tension: short ? 0 : 0.3}]},
    plugins: [valueLabels],
    options: {responsive: true, maintainAspectRatio: false, animation: false, events: [],
      layout: {padding: {top: short ? 13 : 2, left: 4, right: 4, bottom: 3}},
      plugins: {legend: {display: false}, tooltip: {enabled: false}, valueLabels: {show: short}},
      scales: {x: {display: false}, y: {display: false, beginAtZero: false, grace: '5%'}}},
  });
}

// ---------- project ----------
// Project list cache: the overview query is the slowest call, and tab switches must not wait for it.
const projectCache = {days: null, at: 0, list: null};
async function projectList(fresh = false) {
  if (!fresh && projectCache.list && projectCache.days === state.days && Date.now() - projectCache.at < 5 * 60000) return projectCache.list;
  const list = await api(`/api/projects?days=${state.days}`);
  Object.assign(projectCache, {days: state.days, at: Date.now(), list});
  return list;
}
const current = {id: null, tab: null, loaded: new Set()};

async function renderProject(id, tab) {
  const view = $('#view');
  const projects = await projectList();
  const project = projects.find(p => p.id === id);
  if (!project) { view.replaceChildren(el('div', {class: 'empty', text: 'Проект не найден'})); current.id = null; return; }
  charts.forEach(c => c.destroy()); charts.clear();
  view.replaceChildren($('#tpl-project').content.cloneNode(true));
  Object.assign(current, {id, tab: null, loaded: new Set(), domain: project.domain});
  $('#p-title').textContent = project.domain;
  for (const a of document.querySelectorAll('.ptabs a')) {
    a.href = `#/p/${id}/${a.dataset.tab}`;
    a.replaceChildren(icon(a.dataset.tab), TABS[a.dataset.tab]);
  }
  for (const s of project.segments) $('#p-segment').append(el('option', {value: s, text: s}));
  if (!project.segments.includes(state.segment)) state.segment = '';
  $('#p-segment').value = state.segment;
  $('#p-days').value = String(state.days);
  const reload = () => { current.loaded.clear(); showTab(current.tab); };
  $('#p-segment').addEventListener('change', e => { state.segment = e.target.value; state.pick = null; reload(); });
  $('#p-days').addEventListener('change', e => { state.days = Number(e.target.value); reload(); });
  for (const button of document.querySelectorAll('.tabs button')) button.addEventListener('click', () => {
    state.dim = button.dataset.dim; state.pick = null;
    document.querySelectorAll('.tabs button').forEach(b => b.classList.toggle('active', b === button));
    drawTop(); loadBreakdown().catch(showError);
  });
  document.querySelectorAll('.tabs button').forEach(b => b.classList.toggle('active', b.dataset.dim === state.dim));
  $('#bd-metric').value = state.metric;
  $('#bd-metric').addEventListener('change', e => { state.metric = e.target.value; loadBreakdown().catch(showError); });
  $('#bd-reset').addEventListener('click', () => { state.pick = null; drawTop(); loadBreakdown().catch(showError); });
  breakdownCtx = {id};
  $('#l-filter').addEventListener('input', e => { state.lfilter = e.target.value.trim().toLowerCase(); drawDomains(); });
  $('#l-lost').addEventListener('change', e => { state.llost = e.target.checked; drawDomains(); });
  $('#l-filter').value = state.lfilter; $('#l-lost').checked = state.llost;
  await showTab(tab);
}

// Switching tabs only toggles panes; each pane loads its data once per segment/period.
async function showTab(tab) {
  current.tab = tab;
  document.title = `${current.domain} · ${TABS[tab]} · SEO`;
  for (const a of document.querySelectorAll('.ptabs a')) {
    a.classList.toggle('active', a.dataset.tab === tab);
    if (a.dataset.tab === tab) a.setAttribute('aria-current', 'page'); else a.removeAttribute('aria-current');
  }
  for (const pane of document.querySelectorAll('[data-pane]')) pane.hidden = pane.dataset.pane !== tab;
  if (current.loaded.has(tab)) return;
  current.loaded.add(tab);
  try { await loadProject(current.id, tab); }
  catch (error) { current.loaded.delete(tab); showError(error); }
}

let lastPerf = null;
function drawTop() {
  if (!lastPerf) return;
  const keyLabel = {queries: 'Запрос', pages: 'Страница', countries: 'Страна'}[state.dim];
  $('#p-top').replaceChildren(table([
    {label: keyLabel, wide: true, render: r => state.dim === 'pages' ? el('a', {href: r.key, target: '_blank', rel: 'noreferrer', text: r.key, onclick: e => e.stopPropagation()}) : (state.dim === 'countries' ? countryName(r.key) : r.key)},
    {label: 'Клики', num: true, render: r => el('span', {}, num(r.clicks), delta(r.clicks, r.clicks_prev))},
    {label: 'Показы', num: true, render: r => num(r.impressions)},
    {label: 'CTR', num: true, render: r => pct(r.impressions ? r.clicks / r.impressions : 0)},
    {label: 'Позиция', num: true, render: r => pos(r.position)},
  ], lastPerf[state.dim]));
  const rows = [...document.querySelectorAll('#p-top tbody tr')];
  rows.forEach((tr, i) => {
    const key = lastPerf[state.dim][i].key;
    tr.classList.toggle('picked', key === state.pick);
    tr.addEventListener('click', () => { state.pick = state.pick === key ? null : key; drawTop(); loadBreakdown(); });
  });
}

// ISO 3166-1 alpha-3 (as Search Console reports countries) to a Russian name.
const A3 = {rus: 'RU', ukr: 'UA', blr: 'BY', kaz: 'KZ', usa: 'US', deu: 'DE', gbr: 'GB', fra: 'FR', ita: 'IT', esp: 'ES', pol: 'PL', tur: 'TR',
  isr: 'IL', uzb: 'UZ', kgz: 'KG', arm: 'AM', aze: 'AZ', geo: 'GE', mda: 'MD', lva: 'LV', ltu: 'LT', est: 'EE', fin: 'FI', swe: 'SE', nor: 'NO',
  nld: 'NL', bel: 'BE', che: 'CH', aut: 'AT', cze: 'CZ', svk: 'SK', hun: 'HU', rou: 'RO', bgr: 'BG', srb: 'RS', hrv: 'HR', grc: 'GR', prt: 'PT',
  irl: 'IE', dnk: 'DK', can: 'CA', mex: 'MX', bra: 'BR', arg: 'AR', chn: 'CN', jpn: 'JP', kor: 'KR', ind: 'IN', idn: 'ID', tha: 'TH', vnm: 'VN',
  are: 'AE', sau: 'SA', egy: 'EG', aus: 'AU', nzl: 'NZ', zaf: 'ZA', tjk: 'TJ', tkm: 'TM', mng: 'MN', cyp: 'CY', mne: 'ME', svn: 'SI', phl: 'PH', mys: 'MY', sgp: 'SG'};
const regionNames = typeof Intl.DisplayNames === 'function' ? new Intl.DisplayNames(['ru'], {type: 'region'}) : null;
function countryName(code) {
  const a2 = A3[String(code).toLowerCase()];
  try { return a2 && regionNames ? `${regionNames.of(a2)} (${code.toUpperCase()})` : String(code).toUpperCase(); } catch { return String(code).toUpperCase(); }
}
function keyLabel(key) {
  if (state.dim === 'countries') return countryName(key);
  if (state.dim === 'pages') { try { const u = new URL(key); return (u.pathname + u.search) || '/'; } catch { return key; } }
  return key;
}

let breakdownCtx = null;
async function loadBreakdown() {
  if (!breakdownCtx) return;
  const {id} = breakdownCtx;
  const dim = {countries: 'country', pages: 'page', queries: 'query'}[state.dim];
  const params = new URLSearchParams({dim, days: state.days, segment: state.segment});
  if (state.pick) params.set('key', state.pick);
  const data = await api(`/api/projects/${id}/breakdown?${params}`);
  const metric = state.metric;
  const what = {countries: 'стран', pages: 'страниц', queries: 'запросов'}[state.dim];
  $('#bd-title').textContent = state.pick ? `${metric === 'clicks' ? 'Клики' : 'Показы'} по дням: ${keyLabel(state.pick)}` :
    `${metric === 'clicks' ? 'Клики' : 'Показы'} по дням: топ-${data.series.length} ${what}`;
  $('#bd-reset').hidden = !state.pick;
  const covered = data.total.filter(v => v !== null).length;
  $('#bd-note').hidden = covered === data.days.length;
  $('#bd-note').textContent = `Данные по ${what} хранятся за последние дни истории: ${covered} из ${data.days.length} дней периода.`;
  const sets = data.series.map((s, i) => ({label: keyLabel(s.key).slice(0, 60), data: s[metric], borderColor: series(i + 1)}));
  if (!state.pick && metric === 'clicks') {
    const other = data.total.map((t, i) => t === null ? null : Math.max(0, t - data.series.reduce((sum, s) => sum + (s.clicks[i] || 0), 0)));
    if (other.some(v => v)) sets.push({label: 'Остальные', data: other, borderColor: css('--text-secondary'), borderDash: [4, 3]});
  }
  lineChart('c-breakdown', data.days, sets);
}

const note = (node, data, what) => {
  node.hidden = data.exact;
  node.textContent = data.exact ? '' : `Отдельного отчёта «${what}» для поддомена ${state.segment} нет: показаны данные всего проекта (${data.sites.join(', ')}).`;
};

async function loadProject(id, tab) {
  const q = `segment=${encodeURIComponent(state.segment)}`;
  const longDays = Math.max(state.days, 90);
  if (tab === 'perf') { loadPerf(await api(`/api/projects/${id}/performance?days=${state.days}&${q}`)); return loadBreakdown(); }
  if (tab === 'links') return loadLinks(await api(`/api/projects/${id}/links?days=${longDays}&${q}`));
  return loadIndex(await api(`/api/projects/${id}/index?days=${longDays}&${q}`));
}

function loadPerf(perf) {
  setGsc($('[data-pane=perf] .gsc'), gscUrl('perf', perf.gsc));
  lastPerf = perf;
  const t = perf.totals, p = perf.previous;
  $('#p-period').textContent = `${perf.period.start} — ${perf.period.end}, сравнение с ${perf.period.prev_start} — ${perf.period.prev_end}`;
  $('#p-kpis').replaceChildren(
    kpi('Клики', num(t.clicks), delta(t.clicks, p.clicks)),
    kpi('Показы', num(t.impressions), delta(t.impressions, p.impressions)),
    kpi('CTR', pct(t.ctr), delta(t.ctr, p.ctr)),
    kpi('Средняя позиция', pos(t.position), delta(t.position, p.position, true)));
  const days = perf.series.map(r => r.day);
  lineChart('c-clicks', days, [{label: 'Клики', data: perf.series.map(r => r.clicks), borderColor: series(1)}]);
  lineChart('c-impr', days, [{label: 'Показы', data: perf.series.map(r => r.impressions), borderColor: series(7)}]);
  drawTop();

}

let lastLinks = null;
function loadLinks(links) {
  lastLinks = links;
  setGsc($('[data-pane=links] .gsc'), gscUrl('links', links.gsc));
  setGsc($('.gsc-drill'), gscUrl('links/drilldown', links.gsc, '&type=DOMAIN'), 'Таблица в Search Console ↗');
  note($('#l-note'), links, 'Ссылки');
  const lastL = links.series.at(-1), prevL = links.series.at(-2);
  $('#l-kpis').replaceChildren(
    kpi('Внешних ссылок', num(lastL?.total_links), delta(lastL?.total_links, prevL?.total_links)),
    kpi('Доменов-доноров', num(lastL?.domain_count), delta(lastL?.domain_count, prevL?.domain_count)),
    kpi('Последний снимок', lastL ? lastL.day : '—'),
    kpi('Последний апдейт', links.updates[0]?.day || '—'));
  const ld = links.series.map(r => r.day);
  const updateDays = new Set(links.updates.map(u => u.day));
  lineChart('c-links', ld, [
    {label: 'Внешние ссылки', data: links.series.map(r => r.total_links ?? r.domain_links), borderColor: series(1),
     pointRadius: ld.map(d => updateDays.has(d) ? 6 : 0), pointStyle: 'triangle', pointBackgroundColor: series(2), pointBorderColor: css('--surface-1'), pointBorderWidth: 2},
  ], {zero: false, tension: 0});
  lineChart('c-domains', ld, [{label: 'Домены', data: links.series.map(r => r.domain_count), borderColor: series(3)}], {zero: false, tension: 0});
  const updates = $('#l-updates');
  updates.replaceChildren();
  if (!links.updates.length) updates.append(el('div', {class: 'empty', text: links.series.length ? 'Изменений ещё не было: первый снимок — точка отсчёта.' : 'Снимков ссылок нет. Нажмите «Собрать данные» в Search Console (расширение).'}));
  for (const u of links.updates.slice(0, 20)) {
    const head = `${u.day} (к ${u.previous_day}) · +${u.new_domains} новых · −${u.lost_domains} пропало · ${u.changed_domains} изменилось` +
      (u.delta_total !== null ? ` · всего ссылок ${u.delta_total > 0 ? '+' : ''}${fmt.format(u.delta_total)}` : '');
    updates.append(el('details', {class: 'update'}, el('summary', {text: head}), table([
      {label: 'Домен', key: 'domain', wide: true},
      {label: 'Событие', render: r => el('span', {class: `ev-${r.kind}`, text: {new: 'новый', lost: 'пропал', changed: 'изменился'}[r.kind]})},
      {label: 'Было', num: true, render: r => num(r.links_before)},
      {label: 'Стало', num: true, render: r => num(r.links_after)},
    ], u.events || [])));
  }
  drawDomains();
}

const DOMAIN_COLUMNS = [
  {key: 'domain', label: 'Домен'},
  {key: 'links', label: 'Ссылок', num: true},
  {key: 'delta', label: 'Изменение', num: true, title: d => d.previous_day ? `К снимку ${d.previous_day}` : 'Нужен второй снимок'},
  {key: 'delta_period', label: 'За период', num: true, title: d => d.base_day ? `С ${d.base_day}` : 'В выбранном периоде один снимок'},
  {key: 'target_pages', label: 'Целевых страниц', num: true},
  {key: 'first_seen', label: 'Впервые замечен'},
  {key: 'age_days', label: 'Возраст, дн.', num: true},
];
function change(v) {
  if (v === null || v === undefined) return el('span', {class: 'chg zero', text: '—'});
  return el('span', {class: `chg ${v > 0 ? 'up' : v < 0 ? 'down' : 'zero'}`, text: v > 0 ? `+${fmt.format(v)}` : v < 0 ? `−${fmt.format(-v)}` : '0'});
}
function drawDomains() {
  const data = lastLinks;
  if (!data) return;
  const {key, dir} = state.lsort;
  let rows = data.domains.filter(r => (state.llost || r.status !== 'lost') && (!state.lfilter || r.domain.includes(state.lfilter)));
  rows = rows.slice().sort((a, b) => {
    const x = a[key], y = b[key];
    if (x === y) return b.links - a.links || a.domain.localeCompare(b.domain);
    if (x === null || x === undefined) return 1;
    if (y === null || y === undefined) return -1;
    return (typeof x === 'string' ? x.localeCompare(y) : x - y) * dir;
  });
  const active = data.domains.filter(r => r.status !== 'lost').length;
  const fresh = data.domains.filter(r => r.status === 'new').length, lost = data.domains.length - active;
  $('#l-count').textContent = data.latest_day ? `${active} на ${data.latest_day}${fresh ? ` · new ${fresh} (с ${data.new_day})` : ''}${lost ? ` · пропало ${lost}` : ''}` : '';
  if (!rows.length) { $('#l-domains').replaceChildren(el('div', {class: 'empty', text: data.domains.length ? 'Ничего не найдено' : 'Снимков ссылок нет. Нажмите «Собрать данные» в Search Console (расширение).'})); return; }
  const head = el('tr', {}, ...DOMAIN_COLUMNS.map(c => {
    const sorted = c.key === key;
    return el('th', {class: `sortable ${c.num ? 'num' : ''} ${sorted ? 'sorted' : ''}`, title: c.title ? c.title(data) : 'Сортировать',
      'aria-sort': sorted ? (dir > 0 ? 'ascending' : 'descending') : 'none',
      onclick: () => { state.lsort = {key: c.key, dir: sorted ? -dir : (c.num ? -1 : 1)}; drawDomains(); }},
      c.label, sorted ? el('span', {class: 'arrow', text: dir > 0 ? '▲' : '▼'}) : null);
  }));
  const max = data.max_age || 0;
  const body = rows.map(r => {
    const share = r.age_days === null ? 0 : (max ? r.age_days / max : 1);
    return el('tr', {class: r.status},
      el('td', {class: 'dom'},
        el('a', {href: gscUrl('links/drilldown', data.gsc, `&type=DOMAIN&target=&domain=${encodeURIComponent(r.domain)}`) || `https://${r.domain}/`, target: '_blank', rel: 'noreferrer', text: r.domain, title: 'Ссылки с этого домена в Search Console'}),
        r.status ? el('span', {class: `chip ${r.status}`, text: r.status === 'new' ? 'new' : 'пропал', title: r.status === 'new' ? `Впервые замечен в последний апдейт ссылок (${data.new_day})` : 'Пропал с последнего снимка'}) : null,
        el('div', {class: 'age', title: r.age_days === null ? '' : `Возраст ${r.age_days} дн. · ${Math.round(share * 100)}% от самого старого`},
          el('i', {style: `width:${(share * 100).toFixed(1)}%`}))),
      el('td', {class: 'num', text: num(r.links)}),
      el('td', {class: 'num'}, change(r.delta)),
      el('td', {class: 'num'}, change(r.delta_period)),
      el('td', {class: 'num', text: num(r.target_pages)}),
      el('td', {text: r.first_seen || '—'}),
      el('td', {class: 'num', text: r.age_days ?? '—'}));
  });
  $('#l-domains').replaceChildren(el('table', {}, el('thead', {}, head), el('tbody', {}, ...body)));
}

function loadIndex(index) {
  setGsc($('[data-pane=index] .gsc'), gscUrl('index', index.gsc));
  note($('#i-note'), index, 'Индексирование');
  const lastI = index.series.at(-1), prevI = index.series.at(-2);
  $('#i-kpis').replaceChildren(
    kpi('В индексе', num(lastI?.indexed), delta(lastI?.indexed, prevI?.indexed)),
    kpi('Не в индексе', num(lastI?.not_indexed), delta(lastI?.not_indexed, prevI?.not_indexed, true)),
    kpi('Дата отчёта', lastI?.day || '—'));
  const id_ = index.series.map(r => r.day);
  lineChart('c-index', id_, [
    {label: 'Проиндексировано', data: index.series.map(r => r.indexed), borderColor: series(6)},
    {label: 'Не проиндексировано', data: index.series.map(r => r.not_indexed), borderColor: series(8)},
  ], {tension: 0});
  // Reasons: top 6 by latest value, the rest folded into "Прочее".
  const top = index.latest.slice(0, 6).map(r => r.reason);
  const byReason = new Map(top.map(r => [r, new Map()]));
  const other = new Map();
  for (const r of index.reasons) {
    const target = byReason.get(r.reason) || other;
    target.set(r.day, (target.get(r.day) || 0) + r.pages);
  }
  const sets = [...byReason.entries()].map(([reason, values], i) => ({label: reason.length > 48 ? reason.slice(0, 47) + '…' : reason, data: id_.map(d => values.get(d) ?? null), borderColor: series(i + 1)}));
  if (other.size) sets.push({label: 'Прочее', data: id_.map(d => other.get(d) ?? null), borderColor: css('--text-secondary'), borderDash: [4, 3]});
  lineChart('c-reasons', id_, sets, {tension: 0});
  $('#i-reasons').replaceChildren(table([
    {label: 'Причина', key: 'reason', wide: true}, {label: 'Источник', key: 'source'},
    {label: 'Страниц', num: true, render: r => num(r.pages)},
  ], index.latest));
}

// ---------- feed & sync ----------
function plural(n, one, few, many) {
  const m10 = n % 10, m100 = n % 100;
  return m10 === 1 && m100 !== 11 ? one : m10 >= 2 && m10 <= 4 && (m100 < 12 || m100 > 14) ? few : many;
}
// "15.12.2026" over "02:14" for the compact header stamps.
function stamp(iso, dateId, timeId) {
  const d = iso ? new Date(iso) : null;
  $(dateId).textContent = d ? d.toLocaleDateString('ru-RU', {day: '2-digit', month: '2-digit', year: 'numeric'}) : '—';
  $(timeId).textContent = d ? d.toLocaleTimeString('ru-RU', {hour: '2-digit', minute: '2-digit'}) : '';
}
async function loadFeed() {
  const feed = await api('/api/link-updates/days?limit=50');
  stamp(feed.last_check, '#lk-date', '#lk-time');
  $('#feed-check').textContent = feed.last_check ? `Последняя проверка ссылок: ${new Date(feed.last_check).toLocaleString('ru-RU')}` : 'Ссылки ещё не проверялись.';
  const last = feed.days[0];
  $('#last-update').hidden = !last;
  if (last) {
    $('#lu-date').textContent = last.day.split('-').reverse().join('.');
    $('#lu-count').textContent = `(${last.count} ${plural(last.count, 'сайт', 'сайта', 'сайтов')})`;
    $('#last-update').title = last.sites.join(', ');
  }
  $('#feed-rows').replaceChildren(...(feed.days.length ? feed.days.map(d => el('tr', {},
    el('td', {}, el('div', {text: d.day.split('-').reverse().join('.')}), el('div', {class: 'sites', text: d.sites.join(', ')})),
    el('td', {class: 'num', text: d.count}))) : [el('tr', {}, el('td', {colspan: 2, class: 'muted', text: 'Пока апдейтов нет.'}))]));
}
async function loadStatus() {
  const s = await api('/api/status');
  const last = s.last_sync;
  const button = $('#sync-status');
  button.classList.toggle('running', s.sync_running);
  button.classList.toggle('bad', !!s.sync_error || (last && !last.ok && !s.sync_running));
  stamp(last?.started_at, '#st-date', '#st-time');
  if (s.sync_running) $('#st-time').textContent = 'загрузка…';
  button.title = s.sync_error ? `Ошибка: ${s.sync_error.slice(0, 200)}` :
    'Статистика из API: последняя загрузка. Нажмите, чтобы увидеть ход обновления';
  if (s.last_links_check !== undefined) stamp(s.last_links_check, '#lk-date', '#lk-time');
  $('#sync-now').disabled = s.sync_running || !s.google_connected;
  if (s.sync_running) watchSync();
  return s;
}

// ---------- sync progress dialog ----------
const STATUS = {
  pending: {ico: '○', text: 'в очереди'}, running: {ico: null, text: 'загружается'},
  done: {ico: '✓', text: 'готово'}, error: {ico: '⚠', text: 'ошибка'}, skipped: {ico: '–', text: 'пропущен'},
};
let syncTimer = null;
function duration(from, to) {
  if (!from) return '';
  const sec = Math.max(0, Math.round(((to ? new Date(to) : new Date()) - new Date(from)) / 1000));
  return sec < 60 ? `${sec} с` : `${Math.floor(sec / 60)} мин ${sec % 60} с`;
}
function renderProgress(p) {
  const list = p.projects || [];
  const finished = list.filter(x => ['done', 'error', 'skipped'].includes(x.status)).length;
  const errors = list.filter(x => x.status === 'error').length;
  const current = list.find(x => x.status === 'running');
  // Overall share: finished projects plus the share of the one that is loading now.
  const share = list.length ? (finished + (current && current.total ? current.done / current.total : 0)) / list.length : 0;
  $('#sd-bar').style.width = `${(p.running ? share : (p.stage === 'idle' ? 0 : 1)) * 100}%`;
  $('#sd-summary').textContent =
    p.stage === 'idle' ? 'Обновление ещё не запускалось.' :
    p.stage === 'properties' ? 'Получаю список ресурсов из Search Console…' :
    p.running ? `Проекты: ${finished} из ${list.length}${errors ? `, ошибок: ${errors}` : ''} · идёт ${duration(p.started_at)}` :
    p.stage === 'error' ? 'Обновление остановилось с ошибкой.' :
    `Готово: ${list.length - errors} из ${list.length} проектов${errors ? `, ошибок: ${errors}` : ''} · ${duration(p.started_at, p.finished_at)}`;
  $('#sd-error').hidden = !p.error;
  $('#sd-error').textContent = p.error || '';
  $('#sd-ok').textContent = p.running ? 'Свернуть' : 'Закрыть';
  $('#sd-list').replaceChildren(...list.map(x => {
    const st = STATUS[x.status] || STATUS.pending;
    const meta = x.status === 'running' ? `${x.total ? `${x.done}/${x.total} запросов · ` : ''}${duration(x.started_at)}` :
      x.status === 'done' ? `${st.text} · ${duration(x.started_at, x.finished_at)}` : st.text;
    const sub = x.status === 'error' ? x.error : x.status === 'running' ? x.detail : x.status === 'skipped' ? x.detail : '';
    return el('li', {class: x.status},
      el('span', {class: 'ico', 'aria-hidden': 'true'}, st.ico ?? el('span', {class: 'spin'})),
      el('span', {class: 'name', text: x.domain}),
      el('span', {class: 'meta', text: meta}),
      sub ? el('span', {class: 'sub', text: sub}) : null,
      x.status === 'running' && x.total ? el('div', {class: 'bar'}, el('i', {style: `width:${x.done / x.total * 100}%`})) : null);
  }));
  current && $('#sync-dialog').open && $('#sd-list').querySelector('li.running')?.scrollIntoView({block: 'nearest'});
}
async function pollProgress() {
  const p = await api('/api/sync/progress');
  renderProgress(p);
  if (!p.running && syncTimer) {
    clearInterval(syncTimer); syncTimer = null;
    loadStatus(); projectCache.list = null; route(true);
  }
  return p;
}
function watchSync() {
  if (!syncTimer) syncTimer = setInterval(() => pollProgress().catch(() => {}), 1500);
}
function openProgress() {
  const dialog = $('#sync-dialog');
  if (!dialog.open) dialog.showModal();
  pollProgress().then(p => { if (p.running) watchSync(); }).catch(error => { $('#sd-summary').textContent = `Ошибка: ${error.message}`; });
}
$('#sync-now').addEventListener('click', async () => {
  $('#sync-now').disabled = true;
  await api('/api/sync', {method: 'POST'});
  openProgress(); watchSync(); loadStatus();
});
$('#sync-status').addEventListener('click', openProgress);
$('#sd-close').addEventListener('click', () => $('#sync-dialog').close());
$('#sd-ok').addEventListener('click', () => $('#sync-dialog').close());
$('#feed-toggle').addEventListener('click', () => { $('#feed').hidden = !$('#feed').hidden; });
$('#feed-close').addEventListener('click', () => { $('#feed').hidden = true; });

function showError(error) {
  $('#view').replaceChildren(el('div', {class: 'empty', text: `Ошибка: ${error.message}`}));
}
function route(force = false) {
  const match = location.hash.match(/^#\/p\/(\d+)(?:\/(perf|links|index))?/);
  if (match && !force && current.id === Number(match[1]) && $('#p-title')) { showTab(match[2] || 'perf'); return; }
  if (!match) { current.id = null; document.title = 'SEO · Search Console'; charts.forEach(c => c.destroy()); charts.clear(); }
  (match ? renderProject(Number(match[1]), match[2] || 'perf') : renderOverview()).catch(showError);
}
window.addEventListener('hashchange', () => route());
route(); loadFeed(); loadStatus();
setInterval(() => { loadFeed(); loadStatus(); }, 60000);
