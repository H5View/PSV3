import { categoryInfo, escapeHtml, publicationLabel, sourceUrl, timeText } from './data.js';

const select = (name) => document.querySelector(name);
const countries = new Map();
const countryNames = new Intl.DisplayNames(undefined, { type: 'region' });
let briefingController;

export function regionName(code) {
  try { return countryNames.of(code) || code; } catch { return code; }
}

export function renderGeography(summary) {
  const filter = select('#country-filter');
  const active = filter.value;
  for (const country of summary.countries) countries.set(country.code, regionName(country.code));
  if (active && !countries.has(active)) countries.set(active, regionName(active));
  const options = [...countries].sort((left, right) => left[1].localeCompare(right[1]));
  filter.replaceChildren(new Option('All countries', ''), ...options.map(([code, name]) => new Option(name, code)));
  filter.value = active;
  const areas = summary.countries.slice(0, 12).map(({ code, events, mapped }) =>
    `<li><button class="text-button" type="button" data-country="${escapeHtml(code)}">${escapeHtml(regionName(code))}</button>
      <span>${events} developments · ${mapped} mapped</span></li>`).join('');
  const days = summary.timeline.slice(-45);
  const maximum = Math.max(1, ...days.map(day => day.events));
  const timeline = days.map(({ date, events }) => `<button class="timeline-day" type="button"
    data-timeline-day="${escapeHtml(date)}" aria-label="${escapeHtml(date)}, ${events} developments"
    title="${escapeHtml(date)} · ${events} developments"><span style="--volume:${events / maximum}"></span></button>`).join('');
  select('#geo-summary').innerHTML = `<p>${summary.total} developments in the selected range</p>
    ${areas ? `<ul class="geo-countries">${areas}</ul>` : '<p class="subtle">No explicit country attribution in this range.</p>'}
    ${timeline ? `<div class="event-timeline" aria-label="Developments by day">${timeline}</div>
      <p class="subtle">${escapeHtml(days[0].date)} to ${escapeHtml(days.at(-1).date)} · Select a day to explore</p>` : ''}
    <button class="text-button" type="button" id="clear-history">Clear historical dates</button>`;
}

export async function refreshBriefing() {
  briefingController?.abort();
  const controller = new AbortController();
  briefingController = controller;
  const panel = select('#global-briefing-content');
  const period = select('#briefing-period').value;
  const ending = select('#briefing-ending').value;
  const query = ending ? `?${new URLSearchParams({ ending })}` : '';
  try {
    const response = await fetch(`/api/briefings/${period}${query}`, { signal: controller.signal });
    if (!response.ok) throw new Error('Briefing unavailable');
    const result = await response.json();
    if (controller.signal.aborted) return;
    const change = result.total - result.previous_total;
    const shifts = Object.entries(result.category_changes).filter(([, count]) => count)
      .sort(([, a], [, b]) => Math.abs(b) - Math.abs(a)).slice(0, 4)
      .map(([category, count]) => `${escapeHtml(categoryInfo(category).label)} ${count > 0 ? '+' : ''}${count}`);
    const cards = result.developments.map(item => briefingCard(item)).join('');
    panel.innerHTML = `<p class="briefing-window">${escapeHtml(timeText(result.from))} through ${escapeHtml(timeText(result.to))}
      ${result.partial ? ' · In progress' : ''}</p>
      <p><strong>What changed</strong> ${result.total} developments · ${change >= 0 ? '+' : ''}${change} vs the previous period
      ${shifts.length ? ` · ${shifts.join(' · ')}` : ''}</p>
      ${cards ? `<div class="briefing-cards">${cards}</div>` : '<p class="subtle">No published developments in this period.</p>'}`;
  } catch {
    if (!controller.signal.aborted) panel.textContent = 'The briefing is temporarily unavailable.';
  }
}

function briefingCard(item) {
  const priority = [...item.factors].sort((a, b) => b.points - a.points)[0];
  return `<article class="briefing-card">
    <button class="text-button" type="button" data-event-id="${escapeHtml(item.id)}">${escapeHtml(item.headline)}</button>
    <p>${escapeHtml(item.facts)}</p>
    <p class="subtle">Priority ${item.significance}/100${priority ? ` · ${escapeHtml(priority.criterion)}` : ''}</p>
    ${item.analysis ? `<p><strong>AI analysis</strong> ${escapeHtml(item.analysis)}</p>` : ''}
    ${item.links.length ? `<p><strong>Connections</strong> ${item.links.length} evidence-backed links</p>` : ''}
    <p><strong>Follow-up</strong> ${escapeHtml(item.follow_up)}</p>
    <div class="briefing-sources">${item.sources.map((source) => {
      const url = sourceUrl(source.url);
      return url ? `<a href="${escapeHtml(url)}" target="_blank" rel="noopener noreferrer">${escapeHtml(source.name)} ↗</a>` : '';
    }).join('')}</div></article>`;
}

export function entityLinks(event) {
  return (event.entities ?? []).map((entity) => `<li><button type="button" class="text-button"
    data-entity="${escapeHtml(entity.id)}" data-entity-label="${escapeHtml(entity.kind === 'country'
      ? regionName(entity.label) : entity.label)}">${escapeHtml(entity.kind === 'country' ? regionName(entity.label) : entity.label)}</button>
    <span class="subtle">${escapeHtml(entity.role)} · ${escapeHtml(entity.status)}</span></li>`).join('');
}

export function relatedEvidence(link) {
  return (link.evidence ?? []).map(({ source, field, value }) => {
    const url = sourceUrl(source.url);
    return `<li>${escapeHtml(field)} · ${escapeHtml(value)} ${url ? `<a href="${escapeHtml(url)}" target="_blank" rel="noopener noreferrer">Source ↗</a>` : ''}</li>`;
  }).join('');
}

export async function openEntity(button, showDetails) {
  try {
    const query = new URLSearchParams({ entity: button.dataset.entity });
    const response = await fetch(`/api/network?${query}`);
    if (!response.ok) throw new Error('Associated developments unavailable');
    const { events } = await response.json();
    if (!button.isConnected || !button.closest('dialog')?.open) return;
    showDetails(`<h2 id="detail-title" tabindex="-1">${escapeHtml(button.dataset.entityLabel)}</h2>
      <ul class="detail-links">${events.map((event) => `<li><button class="text-button" type="button"
        data-event-id="${escapeHtml(event.id)}">${escapeHtml(event.headline)}</button>
        <p class="subtle">${publicationLabel(event.precision)} ${escapeHtml(timeText(event.published_at, event.precision))}</p></li>`).join('')}</ul>`, button);
  } catch {
    if (button.isConnected && !button.parentElement?.querySelector('.entity-error')) {
      const note = document.createElement('span');
      note.className = 'subtle entity-error';
      note.textContent = ' Related developments are temporarily unavailable.';
      button.insertAdjacentElement('afterend', note);
    }
  }
}
