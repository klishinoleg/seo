'use strict';
const $ = (sel, root = document) => root.querySelector(sel);
const css = name => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
const series = i => css(`--series-${i}`);
const fmt = new Intl.NumberFormat('ru-RU');
const num = v => v === null || v === undefined ? '—' : fmt.format(Math.round(v));
const pct = v => v === null || v === undefined ? '—' : `${(v * 100).toFixed(1)}%`;
const pos = v => v === null || v === undefined ? '—' : v.toFixed(1);
const charts = new Map();
const state = {days: 28, segment: '', dim: 'queries'};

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
async function renderOverview() {
  const view = $('#view');
  view.replaceChildren($('#tpl-overview').content.cloneNode(true));
  $('#ov-days').value = String(state.days);
  $('#ov-days').addEventListener('change', e => { state.days = Number(e.target.value); renderOverview(); });
  const status = await api('/api/status');
  if (!status.google_connected) {
    $('#setup').append(el('div', {class: 'setup'},
      el('b', {text: 'Google не подключён. '}),
      status.client_secret ? 'Выполните ' : 'Положите client_secret.json в папку данных и выполните ',
      el('code', {text: 'python -m seo_dashboard auth'}),
      ', затем нажмите «Обновить из API». Папка данных: ', el('code', {text: status.data_dir})));
  }
  const projects = await api(`/api/projects?days=${state.days}`);
  const cards = $('#cards');
  const draw = filter => {
    cards.replaceChildren();
    const list = projects.filter(p => p.domain.includes(filter.toLowerCase()));
    if (!list.length) cards.append(el('div', {class: 'empty', text: projects.length ? 'Ничего не найдено' : 'Проектов пока нет. Подключите Google или загрузите данные из расширения.'}));
    list.sort((a, b) => b.totals.clicks - a.totals.clicks);
    for (const p of list) {
      const spark = el('canvas', {class: 'spark'});
      const card = el('a', {class: 'card', href: `#/p/${p.id}`},
        el('h3', {}, p.domain, p.last_update ? el('span', {class: 'pill hot', text: `🔗 апдейт ${shortDay(p.last_update)}`}) : null),
        el('div', {class: 'props', text: `${p.properties.length} ресурс(ов)${p.segments.length ? ` · поддомены: ${p.segments.slice(0, 4).join(', ')}${p.segments.length > 4 ? '…' : ''}` : ''}`}),
        el('div', {class: 'row'},
          el('div', {class: 'metric'}, el('b', {}, num(p.totals.clicks), delta(p.totals.clicks, p.previous.clicks)), el('span', {text: 'клики'})),
          el('div', {class: 'metric'}, el('b', {}, num(p.totals.impressions), delta(p.totals.impressions, p.previous.impressions)), el('span', {text: 'показы'})),
          el('div', {class: 'metric'}, el('b', {text: num(p.links?.domain_count)}), el('span', {text: 'домены-доноры'})),
          el('div', {class: 'metric'}, el('b', {text: num(p.index?.indexed)}), el('span', {text: 'в индексе'}))),
        el('div', {class: 'canvas', style: 'height:42px'}, spark));
      cards.append(card);
      new Chart(spark, {type: 'line', data: {labels: p.spark.map((_, i) => i), datasets: [{data: p.spark, borderColor: series(1), borderWidth: 1.5, pointRadius: 0, tension: 0.3}]},
        options: {responsive: true, maintainAspectRatio: false, animation: false, events: [], plugins: {legend: {display: false}, tooltip: {enabled: false}},
          scales: {x: {display: false}, y: {display: false, beginAtZero: true}}}});
    }
  };
  $('#ov-search').addEventListener('input', e => draw(e.target.value));
  draw('');
}

// ---------- project ----------
async function renderProject(id) {
  const view = $('#view');
  view.replaceChildren($('#tpl-project').content.cloneNode(true));
  const projects = await api(`/api/projects?days=${state.days}`);
  const project = projects.find(p => p.id === id);
  if (!project) { view.replaceChildren(el('div', {class: 'empty', text: 'Проект не найден'})); return; }
  $('#p-title').textContent = project.domain;
  for (const s of project.segments) $('#p-segment').append(el('option', {value: s, text: s}));
  if (!project.segments.includes(state.segment)) state.segment = '';
  $('#p-segment').value = state.segment;
  $('#p-days').value = String(state.days);
  $('#p-segment').addEventListener('change', e => { state.segment = e.target.value; loadProject(id); });
  $('#p-days').addEventListener('change', e => { state.days = Number(e.target.value); loadProject(id); });
  for (const button of document.querySelectorAll('.tabs button')) button.addEventListener('click', () => {
    state.dim = button.dataset.dim;
    document.querySelectorAll('.tabs button').forEach(b => b.classList.toggle('active', b === button));
    drawTop();
  });
  await loadProject(id);
}

let lastPerf = null;
function drawTop() {
  if (!lastPerf) return;
  const keyLabel = {queries: 'Запрос', pages: 'Страница', countries: 'Страна'}[state.dim];
  $('#p-top').replaceChildren(table([
    {label: keyLabel, wide: true, render: r => state.dim === 'pages' ? el('a', {href: r.key, target: '_blank', rel: 'noreferrer', text: r.key}) : (state.dim === 'countries' ? r.key.toUpperCase() : r.key)},
    {label: 'Клики', num: true, render: r => el('span', {}, num(r.clicks), delta(r.clicks, r.clicks_prev))},
    {label: 'Показы', num: true, render: r => num(r.impressions)},
    {label: 'CTR', num: true, render: r => pct(r.impressions ? r.clicks / r.impressions : 0)},
    {label: 'Позиция', num: true, render: r => pos(r.position)},
  ], lastPerf[state.dim]));
}

async function loadProject(id) {
  const q = `segment=${encodeURIComponent(state.segment)}`;
  const linkDays = Math.max(state.days, 90);
  const [perf, links, index] = await Promise.all([
    api(`/api/projects/${id}/performance?days=${state.days}&${q}`),
    api(`/api/projects/${id}/links?days=${linkDays}&${q}`),
    api(`/api/projects/${id}/index?days=${linkDays}&${q}`),
  ]);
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

  // Links
  const note = (node, data, what) => {
    node.hidden = data.exact;
    node.textContent = data.exact ? '' : `Отдельного отчёта «${what}» для поддомена ${state.segment} нет: показаны данные всего проекта (${data.sites.join(', ')}).`;
  };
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
  $('#l-domains').replaceChildren(table([
    {label: 'Домен', key: 'domain', wide: true},
    {label: 'Страниц со ссылками', num: true, render: r => num(r.links)},
    {label: 'Целевых страниц', num: true, render: r => num(r.target_pages)},
    {label: 'Впервые замечен', key: 'first_seen'},
  ], links.domains));

  // Indexing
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
async function loadFeed() {
  const feed = await api('/api/link-updates?limit=100');
  const badge = $('#feed-badge');
  badge.hidden = !feed.unseen; badge.textContent = feed.unseen;
  const wide = feed.by_day.filter(d => d.projects > 1).slice(0, 5);
  $('#feed-days').textContent = wide.length ? `Вероятные апдейты Google (изменилось несколько проектов в один день): ${wide.map(d => `${d.day} — ${d.projects} проект.`).join('; ')}` : '';
  $('#feed-list').replaceChildren(...(feed.updates.length ? feed.updates.map(u => el('li', {class: u.seen ? '' : 'unseen'},
    el('a', {href: `#/p/${u.project_id}`, text: u.project}), ` · ${u.day}: +${u.new_domains} / −${u.lost_domains} доменов, ${u.changed_domains} изм.` +
    (u.delta_total !== null ? `, всего ссылок ${u.delta_total > 0 ? '+' : ''}${fmt.format(u.delta_total)}` : ''),
    el('div', {class: 'muted', text: u.site_url}))) : [el('li', {class: 'muted', text: 'Пока апдейтов нет.'})]));
}
async function loadStatus() {
  const s = await api('/api/status');
  const last = s.last_sync;
  const button = $('#sync-status');
  button.classList.toggle('running', s.sync_running);
  button.replaceChildren(...(s.sync_running ? [el('span', {class: 'spin'}), ' Идёт загрузка из API — подробнее'] : [
    s.sync_error ? `Ошибка: ${s.sync_error.slice(0, 120)}` :
    last ? `API: ${new Date(last.started_at).toLocaleString('ru-RU')}${last.ok ? '' : ' (с ошибками)'}` : 'API ещё не загружался']));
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
    loadStatus(); route();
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
$('#feed-seen').addEventListener('click', async () => { await api('/api/link-updates/seen', {method: 'POST'}); loadFeed(); });

function route() {
  charts.forEach(c => c.destroy()); charts.clear();
  const match = location.hash.match(/^#\/p\/(\d+)/);
  (match ? renderProject(Number(match[1])) : renderOverview()).catch(error => {
    $('#view').replaceChildren(el('div', {class: 'empty', text: `Ошибка: ${error.message}`}));
  });
}
window.addEventListener('hashchange', route);
route(); loadFeed(); loadStatus();
setInterval(() => { loadFeed(); loadStatus(); }, 60000);
