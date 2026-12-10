import { categoryInfo, escapeHtml, publicationLabel, sourceUrl, timeText, todayUtcDate } from './data.js';

const select = (name) => document.querySelector(name);
const countries = new Map();
const countryNames = new Intl.DisplayNames(undefined, { type: 'region' });
let briefingController;

export function regionName(code) {
  try { return countryNames.of(code) || code; } catch { return code; }
}

export function renderGeography(summary, { activeCategory = '', activeCountry = '', activeFrom = '', activeThrough = '' } = {}) {
  const filter = select('#country-filter');
  const active = filter.value || activeCountry;
  for (const country of summary.countries) countries.set(country.code, regionName(country.code));
  if (active && !countries.has(active)) countries.set(active, regionName(active));
  const options = [...countries].sort((left, right) => left[1].localeCompare(right[1]));
  filter.replaceChildren(new Option('All countries', ''), ...options.map(([code, name]) => new Option(name, code)));
  filter.value = active;

  const totalMetric = select('#metric-total');
  const countryMetric = select('#metric-countries');
  if (totalMetric) totalMetric.textContent = `${summary.total} ${summary.total === 1 ? 'development' : 'developments'}`;
  if (countryMetric) {
    const count = summary.countries.length;
    countryMetric.textContent = `${count} ${count === 1 ? 'jurisdiction' : 'jurisdictions'}`;
  }

  const categoryEntries = Object.entries(summary.categories ?? {}).sort(([, a], [, b]) => b - a);
  const categoryBreakdown = categoryEntries.length
    ? `<div class="geo-categories" aria-label="Category distribution">${categoryEntries.map(([cat, count]) => {
      const info = categoryInfo(cat);
      const selected = activeCategory === cat;
      return `<button class="geo-chip${selected ? ' is-active' : ''}" type="button" data-filter-category="${escapeHtml(cat)}" aria-pressed="${selected}"><span class="category-dot category-${escapeHtml(cat)}" aria-hidden="true"></span><span>${escapeHtml(info.label)}</span><strong>${count}</strong></button>`;
    }).join('')}</div>`
    : '';

  const maxCountry = Math.max(1, ...summary.countries.slice(0, 8).map((c) => c.events));
  const areas = summary.countries.slice(0, 8).map(({ code, events, mapped }) => {
    const selected = active === code;
    return `<li><button class="text-button geo-country-btn${selected ? ' is-active' : ''}" type="button" data-country="${escapeHtml(code)}" aria-pressed="${selected}">${escapeHtml(regionName(code))}</button>
      <span class="geo-bar-wrap"><span class="geo-bar" style="--share:${events / maxCountry}"></span></span>
      <span class="geo-counts">${events} · ${mapped} mapped</span></li>`;
  }).join('');

  const days = summary.timeline.slice(-45);
  const maximum = Math.max(1, ...days.map((day) => day.events));
  const timeline = days.map(({ date, events }) => {
    const selected = activeFrom === date && activeThrough === date;
    return `<button class="timeline-day${selected ? ' is-active' : ''}" type="button"
      data-timeline-day="${escapeHtml(date)}" aria-pressed="${selected}" aria-label="${escapeHtml(date)}, ${events} developments"
      title="${escapeHtml(date)} · ${events} developments"><span style="--volume:${events / maximum}"></span></button>`;
  }).join('');
  const hasDates = Boolean(activeFrom || activeThrough);

  select('#geo-summary').innerHTML = `<div class="geo-header">
      <span class="eyebrow">Activity &amp; distribution · ${summary.total} in range</span>
      ${hasDates ? '<button class="text-button" type="button" id="clear-history">Clear dates</button>' : ''}
    </div>
    ${timeline ? `<div class="timeline-block"><div class="event-timeline" aria-label="Developments by UTC day">${timeline}</div>
      <p class="subtle geo-range-note">${escapeHtml(days[0].date)} — ${escapeHtml(days.at(-1).date)} UTC · Select bar to isolate day</p></div>` : ''}
    ${categoryBreakdown}
    ${areas ? `<ul class="geo-countries">${areas}</ul>` : '<p class="subtle">No explicit country attribution in this range.</p>'}`;
}

export async function refreshBriefing({ noCache = false } = {}) {
  const panel = select('#global-briefing-content');
  const period = select('#briefing-period').value;
  const endingInput = select('#briefing-ending');
  const today = todayUtcDate();
  endingInput.max = today;
  const ending = endingInput.value;
  if (ending && (ending > today || ending < '1900-01-08')) {
    panel.innerHTML = '<p class="empty-message">Select a briefing date between 1900-01-08 and today (UTC).</p>';
    return;
  }
  briefingController?.abort();
  const controller = new AbortController();
  briefingController = controller;
  const query = ending ? `?${new URLSearchParams({ ending })}` : '';
  try {
    const response = await fetch(`/api/briefings/${period}${query}`, {
      signal: controller.signal,
      cache: noCache ? 'no-cache' : 'default',
    });
    if (!response.ok) throw new Error('Briefing unavailable');
    const result = await response.json();
    if (controller.signal.aborted) return;
    const change = result.total - result.previous_total;
    const shifts = Object.entries(result.category_changes).filter(([, count]) => count)
      .sort(([, a], [, b]) => Math.abs(b) - Math.abs(a)).slice(0, 4)
      .map(([category, count]) => `<span class="shift-pill">${escapeHtml(categoryInfo(category).label)} ${count > 0 ? '+' : ''}${count}</span>`);
    const cards = result.developments.map((item) => briefingCard(item)).join('');
    panel.innerHTML = `<div class="briefing-summary-bar">
        <p class="briefing-window">${escapeHtml(timeText(result.from))} — ${escapeHtml(timeText(result.to))}${result.partial ? ' <span class="badge-inline">In progress</span>' : ''}</p>
        <p class="briefing-deltas"><strong>Period delta</strong> <span>${result.total} developments</span> <span class="delta-badge ${change > 0 ? 'is-up' : change < 0 ? 'is-down' : ''}">${change >= 0 ? '+' : ''}${change} vs prior ${escapeHtml(period === 'daily' ? 'day' : 'week')}</span>${shifts.join('')}</p>
      </div>
      ${cards ? `<div class="briefing-cards">${cards}</div>` : '<p class="subtle">No published developments in this period.</p>'}`;
  } catch {
    if (!controller.signal.aborted) panel.innerHTML = '<p class="empty-message">The briefing is temporarily unavailable.</p>';
  }
}

function briefingCard(item) {
  const priority = [...item.factors].sort((a, b) => b.points - a.points)[0];
  return `<article class="briefing-card">
    <div class="briefing-card-top">
      <span class="score" title="Significance ${item.significance} of 100">${item.significance}<span> / 100</span></span>
      ${priority ? `<span class="subtle">${escapeHtml(priority.criterion)}</span>` : ''}
    </div>
    <button class="text-button briefing-card-title" type="button" data-event-id="${escapeHtml(item.id)}">${escapeHtml(item.headline)}</button>
    <p>${escapeHtml(item.facts)}</p>
    ${item.analysis ? `<div class="briefing-ai"><span class="eyebrow">AI analysis · ${escapeHtml(item.analysis_model || 'local model')}</span><p>${escapeHtml(item.analysis)}</p></div>` : ''}
    ${item.links.length ? `<p class="subtle"><strong>Verified connections</strong> ${item.links.length} evidence-backed ${item.links.length === 1 ? 'link' : 'links'}</p>` : ''}
    <p class="briefing-followup"><strong>Follow-up</strong> ${escapeHtml(item.follow_up)}</p>
    <div class="briefing-sources">${item.sources.map((source) => {
      const url = sourceUrl(source.url);
      return url ? `<a href="${escapeHtml(url)}" target="_blank" rel="noopener noreferrer">${escapeHtml(source.name)} ↗</a>` : '';
    }).join('')}</div></article>`;
}

export function entityLinks(event) {
  return (event.entities ?? []).map((entity) => `<li>
    <button type="button" class="text-button"
      data-entity="${escapeHtml(entity.id)}"
      data-entity-label="${escapeHtml(entity.kind === 'country' ? regionName(entity.label) : entity.label)}"
      data-entity-kind="${escapeHtml(entity.kind)}"
      data-entity-code="${entity.kind === 'country' ? escapeHtml(entity.label) : ''}">${escapeHtml(entity.kind === 'country' ? regionName(entity.label) : entity.label)}</button>
    <span class="entity-meta">
      <span class="status-tag status-${escapeHtml(entity.status)}">${escapeHtml(entity.status)}</span>
      <span class="subtle">${escapeHtml(entity.kind)} · ${escapeHtml(entity.role)}</span>
    </span>
  </li>`).join('');
}

export function relatedEvidence(link) {
  return (link.evidence ?? []).map(({ source, field, value }) => {
    const url = sourceUrl(source.url);
    return `<li>${escapeHtml(field)} · <code>${escapeHtml(value)}</code> ${url ? `<a href="${escapeHtml(url)}" target="_blank" rel="noopener noreferrer">Source ↗</a>` : ''}</li>`;
  }).join('');
}

export async function openEntity(button, showDetails) {
  try {
    const entityId = button.dataset.entity;
    const query = new URLSearchParams({ entity: entityId });
    const response = await fetch(`/api/network?${query}`);
    if (!response.ok) throw new Error('Associated developments unavailable');
    const { events } = await response.json();
    if (!button.isConnected || !button.closest('dialog')?.open) return;
    const kind = button.dataset.entityKind ? `<p class="subtle entity-kicker">Entity network · ${escapeHtml(button.dataset.entityKind)}</p>` : '';
    const countryCode = button.dataset.entityCode;
    const filterAction = countryCode && /^[A-Z]{2}$/.test(countryCode)
      ? `<div class="detail-actions"><button class="control locate-btn" type="button" data-filter-country="${escapeHtml(countryCode)}">Filter dashboard by ${escapeHtml(regionName(countryCode))}</button></div>`
      : '';
    showDetails(`${kind}<h2 id="detail-title" tabindex="-1">${escapeHtml(button.dataset.entityLabel)}</h2>
      <p class="subtle">${events.length} connected ${events.length === 1 ? 'record' : 'records'} in chronological order</p>
      ${filterAction}
      <ul class="detail-links network-list">${events.map((event) => {
        const links = event.entities ?? [];
        const status = links[0]?.status ?? 'verified';
        const proof = links.flatMap((link) => (link.evidence ?? []).map((item) => `${link.role}: ${item.field} (${item.value})`));
        return `<li><button class="text-button" type="button" data-event-id="${escapeHtml(event.id)}">${escapeHtml(event.headline)}</button>
          <p class="subtle"><span class="status-tag status-${escapeHtml(status)}">${escapeHtml(status)}</span> ${publicationLabel(event.precision)} ${escapeHtml(timeText(event.published_at, event.precision))}</p>
          ${proof.length ? `<p class="relation-proof">${escapeHtml(proof[0])}</p>` : ''}</li>`;
      }).join('')}</ul>`, button, { kicker: 'ENTITY NETWORK', pushHistory: true });
  } catch {
    if (button.isConnected && !button.parentElement?.querySelector('.entity-error')) {
      const note = document.createElement('span');
      note.className = 'subtle entity-error';
      note.textContent = ' Related developments are temporarily unavailable.';
      button.insertAdjacentElement('afterend', note);
    }
  }
}
