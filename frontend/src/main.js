import './style.css';
import { categories, categoryInfo, escapeHtml, hasCoordinates, publicationLabel, sourceUrl, timeText } from './data.js';
import { entityLinks, openEntity, refreshBriefing, relatedEvidence, renderGeography } from './history.js';

const select = (selector) => document.querySelector(selector);
const filters = select('#filters');
const dialog = select('#event-dialog');
const detail = select('#event-detail');
const sourcePopover = select('#source-popover');
const freshnessButton = select('#freshness-button');
const notice = select('#request-notice');
const pageSize = 100;
const eventsById = new Map();
let events = [];
let mappedEvents = [];
let mapTruncated = false;
let nextOffset = null;
let freshness = null;
let refreshController;
let detailController;
let returnFocus;
let globe;

for (const [id, { label }] of Object.entries(categories)) {
  select('#category-filter').add(new Option(label, id));
}
select('#legend').innerHTML = Object.entries(categories).map(([id, { label }]) => (
  `<span>${categoryDot(id)}${label}</span>`
)).join('');

function categoryDot(category) {
  const knownCategory = Object.hasOwn(categories, category) ? category : 'other';
  return `<span class="category-dot category-${knownCategory}" aria-hidden="true"></span>`;
}

function categoryLabel(category) {
  return `<span class="category-label">${categoryDot(category)}${categoryInfo(category).label}</span>`;
}

function timeElement(value, precision) {
  return value
    ? `<time datetime="${escapeHtml(value)}">${escapeHtml(timeText(value, precision))}</time>`
    : 'Unavailable';
}

function eventMeta(event) {
  const source = event.sources[0];
  const location = event.location?.label;
  return `${categoryLabel(event.category)}<span>${escapeHtml(location || source?.name || 'Location unavailable')}</span>`;
}

function rankedEvents(list, max = list.length) {
  return [...list].sort((a, b) => b.significance - a.significance
    || Date.parse(b.published_at) - Date.parse(a.published_at)
    || a.id.localeCompare(b.id)).slice(0, max);
}

function renderFreshness(error = false) {
  const state = error ? 'unavailable' : freshness?.state ?? 'unavailable';
  const labels = { fresh: 'Sources current', stale: 'Sources delayed', unavailable: 'Source status unavailable' };
  select('#freshness-label').textContent = labels[state] ?? labels.unavailable;
  freshnessButton.dataset.state = state;
  select('#last-collection').innerHTML = timeElement(freshness?.last_collection_at);
  sourcePopover.innerHTML = `<h2>Source freshness</h2>${error ? '<p>The latest check could not reach the published feed.</p>' : ''}${
    freshness?.sources.length
      ? `<ul>${freshness.sources.map((source) => `<li><span>${escapeHtml(source.name)}${source.rolling_feed ? ' · Rolling feed' : ' · Dated archive'}</span><span>${timeElement(source.last_success_at)} · ${escapeHtml(labels[source.state] ?? labels.unavailable)}</span></li>`).join('')}</ul>`
      : '<p>Source collection times will appear here when available.</p>'
  }${freshness ? '<p>Freshness follows the collection schedule for each source. Rolling feeds retain only their latest provider snapshot.</p>' : ''}`;
}

function renderEvents(availability = 'ready') {
  const briefing = select('#briefing');
  const feed = select('#feed-events');
  const mapped = mappedEvents;
  const mappedList = select('#mapped-list');
  mappedList.hidden = !mapped.length;
  select('#mapped-events').innerHTML = rankedEvents(mapped).map((event) => detailButton(event)).join('');
  select('#map-count').textContent = `${mapped.length} mapped${mapTruncated ? ' · narrow filters to see more' : ''}`;
  globe?.setEvents(mapped, mapHours());
  select('#feed-count').textContent = nextOffset === null
    ? `${events.length} ${events.length === 1 ? 'development' : 'developments'}`
    : `${events.length} shown`;

  if (!events.length) {
    const neverPublished = freshness?.state === 'unavailable' && !freshness.last_collection_at;
    const messages = {
      loading: ['Checking published developments…', 'Checking published developments…'],
      unavailable: ['The published feed could not be reached.', 'Use Refresh to check for published intelligence again.'],
      ready: neverPublished
        ? ['No briefing is available yet.', 'Published developments will appear here after the first collection.']
        : ['No developments match these filters.', 'Select a wider time range or lower significance threshold.'],
    };
    const [brief, list] = messages[availability];
    briefing.innerHTML = `<p class="empty-message">${brief}</p>`;
    feed.innerHTML = `<p class="empty-message">${list}</p>`;
    return;
  }

  briefing.innerHTML = `<ol class="brief-list">${rankedEvents(events, 4).map((event) => `
    <li><button type="button" class="brief-event" data-event-id="${escapeHtml(event.id)}">
      <span class="brief-top">${categoryLabel(event.category)}<span class="score" title="Significance ${event.significance} of 100">${event.significance}<span> / 100</span></span></span>
      <span class="brief-title">${escapeHtml(event.headline)}</span>
      <span class="brief-summary">${escapeHtml(event.summary)}</span>
      <span class="brief-time">${publicationLabel(event.published_precision)} ${timeElement(event.published_at, event.published_precision)}</span>
    </button></li>`).join('')}</ol>`;

  const recent = [...events].sort((a, b) => Date.parse(b.published_at) - Date.parse(a.published_at) || a.id.localeCompare(b.id));
  feed.innerHTML = `<ul class="feed-list">${recent.map((event) => `<li>${detailButton(event, true)}</li>`).join('')}</ul>${
    nextOffset === null ? '' : '<div class="feed-actions"><button class="control" id="more-events" type="button">Load more developments</button></div>'
  }`;
}

function mapHours() {
  const from = filters.elements.start_date.value;
  const through = filters.elements.end_date.value;
  if (!from) return Number(filters.elements.hours.value);
  const end = through ? Date.parse(through) + 86_400_000 : Date.now();
  return Math.max(24, (end - Date.parse(from)) / 3_600_000);
}

function detailButton(event, full = false) {
  return `<button type="button" class="event-row" data-event-id="${escapeHtml(event.id)}">
    <span class="event-row-text"><span class="event-row-meta">${eventMeta(event)}</span><span class="event-row-title">${escapeHtml(event.headline)}</span>${
      full ? `<span class="event-row-summary">${escapeHtml(event.summary)}</span>` : ''
    }</span>
    <span class="event-row-aside"><span class="score" title="Significance ${event.significance} of 100">${event.significance}<span> / 100</span></span><span class="event-row-date">${publicationLabel(event.published_precision)} ${timeElement(event.published_at, event.published_precision)}</span></span>
    <span class="event-row-arrow" aria-hidden="true">›</span>
  </button>`;
}

async function refreshEvents({ changeFilters = false, append = false, background = false } = {}) {
  if (background && (document.hidden || dialog.open || refreshController)) return;
  if (append && nextOffset === null) return;
  const fromDate = filters.elements.start_date.value;
  const throughDate = filters.elements.end_date.value;
  const todayUtc = new Date().toISOString().slice(0, 10);
  if ((fromDate && throughDate && fromDate > throughDate) || (throughDate && throughDate > todayUtc) || (fromDate && fromDate > todayUtc)) {
    notice.textContent = 'Historical dates must be ordered and cannot extend past today (UTC).';
    notice.hidden = false;
    return;
  }
  refreshController?.abort();
  const controller = new AbortController();
  refreshController = controller;
  if (changeFilters) {
    events = [];
    mappedEvents = [];
    mapTruncated = false;
    nextOffset = null;
    renderEvents('loading');
  }
  const offset = append ? nextOffset : 0;
  const query = new URLSearchParams(new FormData(filters));
  for (const key of ['category', 'country', 'start_date', 'end_date']) if (!query.get(key)) query.delete(key);
  if (query.has('start_date') || query.has('end_date')) query.delete('hours');
  query.set('limit', String(pageSize));
  query.set('offset', String(offset));
  select('#refresh').disabled = true;
  if (append) select('#more-events').disabled = true;

  try {
    const mapQuery = new URLSearchParams(query);
    mapQuery.set('offset', '0');
    mapQuery.set('limit', '500');
    mapQuery.set('mapped_only', 'true');
    const load = async (params) => {
      const response = await fetch(`/api/events?${params}`, { signal: controller.signal, cache: 'no-cache' });
      if (!response.ok) throw new Error('Feed unavailable');
      return response.json();
    };
    const summarize = async () => {
      const response = await fetch(`/api/geography?${query}`, { signal: controller.signal, cache: 'no-cache' });
      return response.ok ? response.json() : null;
    };
    const [result, mapResult, geography] = await Promise.all([load(query), append ? null : load(mapQuery),
      append ? null : summarize().catch(() => null)]);
    if (controller.signal.aborted) return;
    const previousEvents = new Map(events.map((event) => [event.id, event]));
    const previousOffset = nextOffset;
    const received = append ? new Map(previousEvents) : new Map();
    for (const event of result.events) {
      received.set(event.id, event);
      eventsById.set(event.id, event);
    }
    const previousMapped = mappedEvents;
    if (mapResult) {
      mappedEvents = mapResult.events.filter(hasCoordinates);
      mapTruncated = mapResult.next_offset !== null;
      for (const event of mappedEvents) eventsById.set(event.id, event);
    }
    if (geography) renderGeography(geography);
    freshness = result.freshness;
    renderFreshness();
    const delayed = freshness.state === 'stale';
    notice.textContent = delayed ? 'Some sources are delayed. Published intelligence remains available.' : '';
    notice.hidden = !delayed;
    if (!background || events.length <= pageSize) {
      events = [...received.values()];
      nextOffset = result.next_offset ?? null;
      if (!background || previousOffset !== nextOffset || JSON.stringify(events) !== JSON.stringify([...previousEvents.values()])) renderEvents();
      else if (JSON.stringify(mappedEvents) !== JSON.stringify(previousMapped)) renderEvents();
    } else if (JSON.stringify(mappedEvents) !== JSON.stringify(previousMapped)) {
      renderEvents();
    }
    if (append) {
      const firstNew = result.events.find((event) => !previousEvents.has(event.id));
      const newRow = firstNew && select(`#feed-events [data-event-id="${CSS.escape(firstNew.id)}"]`);
      (newRow || select('#more-events') || select('#refresh')).focus({ preventScroll: !newRow });
    }
  } catch (error) {
    if (controller.signal.aborted) return;
    renderFreshness(true);
    notice.textContent = events.length
      ? 'The latest feed check failed. Showing previously loaded developments.'
      : 'The published feed is temporarily unavailable.';
    notice.hidden = false;
    renderEvents('unavailable');
  } finally {
    if (refreshController === controller) {
      refreshController = undefined;
      select('#refresh').disabled = false;
    }
  }
}

function detailSection(title, html) {
  return `<section class="event-section"><h3>${title}</h3>${html}</section>`;
}

function eventDetails(event) {
  const evidence = {
    'single-primary': 'One primary source',
    'multiple-primary': 'Multiple primary sources',
    'shared-primary': 'Multiple reports with a shared source identifier',
  }[event.evidence_quality] ?? event.evidence_quality;
  const sources = event.sources.map((source) => {
    const url = sourceUrl(source.url);
    const cite = escapeHtml(source.name);
    const heading = url ? `<a href="${escapeHtml(url)}" target="_blank" rel="noopener noreferrer">${cite} <span aria-hidden="true">↗</span></a>` : cite;
    return `<li><span>${heading}</span><span>${publicationLabel(source.published_precision)} ${timeElement(source.published_at, source.published_precision)}</span></li>`;
  }).join('');
  const links = event.relationships?.length
    ? event.relationships : event.related_event_ids.map((event_id) => ({ event_id }));
  const relationships = links.map((link) => {
    const { event_id, basis } = link;
    const related = eventsById.get(event_id);
    const proof = relatedEvidence(link);
    return `<li><button class="text-button" type="button" data-event-id="${escapeHtml(event_id)}">${escapeHtml(related?.headline ?? 'Open related record')} <span aria-hidden="true">›</span></button>
      ${basis ? `<p class="subtle">${escapeHtml(link.status ?? 'verified')} · ${escapeHtml(basis)}</p>` : ''}
      ${proof ? `<ul class="relation-proof">${proof}</ul>` : ''}</li>`;
  }).join('');
  const entities = entityLinks(event);
  const factors = (event.score_factors ?? []).map(({ criterion, points }) =>
    `<li>${escapeHtml(criterion)} · ${escapeHtml(points)} points</li>`).join('');
  const analysisSource = event.sources.find((source) => source.source_id === event.analysis_source_id);
  const location = event.location;
  const precisionLabels = { exact: 'provider-reported point', regional: 'regional accuracy', country: 'country-level coverage' };
  const precision = precisionLabels[location?.precision];
  const locale = location ? `${escapeHtml(location.label)}${precision ? ` (${escapeHtml(precision)})` : ''}` : 'Unavailable';
  const coords = hasCoordinates(event) ? ` · ${location.latitude.toFixed(2)}°, ${location.longitude.toFixed(2)}°` : '';
  const interpretation = [event.why_it_matters ? `<h4>Why it matters</h4><p>${escapeHtml(event.why_it_matters)}</p>` : '', event.analysis ? `<h4>Analysis</h4><p>${escapeHtml(event.analysis)}</p>` : ''].join('');
  return `<div class="detail-meta">${categoryLabel(event.category)}<span class="score">${event.significance}<span> / 100 significance</span></span></div>
    <h2 id="detail-title" tabindex="-1">${escapeHtml(event.headline)}</h2>
    ${detailSection('Source summary', `<p>${escapeHtml(event.summary)}</p>`)}
    ${detailSection(event.analysis_model ? 'AI interpretation' : 'Interpretation', interpretation
      ? `${event.analysis_model ? `<p class="subtle">Generated with ${escapeHtml(event.analysis_model)}${analysisSource ? ` from ${escapeHtml(analysisSource.name)}` : ''}</p>` : ''}${interpretation}`
      : '<p class="subtle">No interpretation has been published.</p>')}
    ${detailSection('Event record', `<dl>
      <dt>Location</dt><dd>${locale}${coords}</dd>
      <dt>Evidence</dt><dd>${escapeHtml(evidence)}</dd>
      <dt>${publicationLabel(event.published_precision)}</dt><dd>${timeElement(event.published_at, event.published_precision)}</dd>
      <dt>Collected</dt><dd>${timeElement(event.collected_at)}</dd>
      <dt>Updated</dt><dd>${timeElement(event.updated_at)}</dd>
      ${event.organizations.length ? `<dt>Organizations</dt><dd>${escapeHtml(event.organizations.join(', '))}</dd>` : ''}
      ${event.countries.length ? `<dt>Countries</dt><dd>${escapeHtml(event.countries.join(', '))}</dd>` : ''}
    </dl>`)}
    ${factors ? detailSection('Significance criteria', `<ul>${factors}</ul>`) : ''}
    ${detailSection('Original sources', `<ul class="detail-sources">${sources}</ul>`)}
    ${entities ? detailSection('Connected entities', `<ul class="detail-links">${entities}</ul>`) : ''}
    ${detailSection('Related developments', relationships ? `<ul class="detail-links">${relationships}</ul>` : '<p class="subtle">No linked developments have been published.</p>')}`;
}

function showDetails(html, trigger) {
  if (!dialog.open) {
    returnFocus = trigger || document.activeElement;
    dialog.showModal();
  }
  detail.innerHTML = html;
  detail.scrollTop = 0;
  select('#detail-title').focus({ preventScroll: true });
}

async function openEvent(id, trigger) {
  detailController?.abort();
  let event = eventsById.get(id);
  if (event) {
    showDetails(eventDetails(event), trigger);
    return;
  }
  const controller = new AbortController();
  detailController = controller;
  showDetails('<h2 id="detail-title" tabindex="-1">Intelligence record</h2><p role="status">Loading development…</p>', trigger);
  try {
    const response = await fetch(`/api/events/${encodeURIComponent(id)}`, { signal: controller.signal });
    if (!response.ok) throw new Error('Event unavailable');
    event = await response.json();
    if (!controller.signal.aborted) {
      eventsById.set(event.id, event);
      showDetails(eventDetails(event), trigger);
    }
  } catch (error) {
    if (!controller.signal.aborted) showDetails('<h2 id="detail-title" tabindex="-1">Development unavailable</h2><p>This record could not be loaded.</p>', trigger);
  }
}

function openMarker(members, trigger) {
  if (members.length === 1) {
    openEvent(members[0].id, trigger);
    return;
  }
  detailController?.abort();
  showDetails(`<h2 id="detail-title" tabindex="-1">${members.length} developments</h2><p class="subtle">These source locations overlap at this zoom level.</p><div class="cluster-events">${rankedEvents(members).map((event) => detailButton(event)).join('')}</div>`, trigger);
}

function toggleFreshness(open) {
  sourcePopover.hidden = !open;
  freshnessButton.setAttribute('aria-expanded', String(open));
}

filters.addEventListener('change', () => refreshEvents({ changeFilters: true }));
filters.addEventListener('submit', (event) => event.preventDefault());
select('#briefing-period').addEventListener('change', refreshBriefing);
select('#briefing-ending').addEventListener('change', refreshBriefing);
select('#refresh').addEventListener('click', () => { refreshEvents(); refreshBriefing(); });
select('#close-detail').addEventListener('click', () => dialog.close());
dialog.addEventListener('close', () => {
  detailController?.abort();
  if (returnFocus?.isConnected) returnFocus.focus();
  else select('#map-title').closest('section').querySelector('summary')?.focus();
});
dialog.addEventListener('click', (event) => {
  if (event.target !== dialog) return;
  const bounds = dialog.getBoundingClientRect();
  if (event.clientX < bounds.left || event.clientX > bounds.right || event.clientY < bounds.top || event.clientY > bounds.bottom) dialog.close();
});
freshnessButton.addEventListener('click', () => toggleFreshness(sourcePopover.hidden));
document.addEventListener('keydown', (event) => {
  if (event.key === 'Escape' && !sourcePopover.hidden) {
    toggleFreshness(false);
    freshnessButton.focus();
  }
});
document.addEventListener('click', (event) => {
  const button = event.target.closest('button[data-event-id]');
  if (button) openEvent(button.dataset.eventId, button);
  const entity = event.target.closest('button[data-entity]');
  if (entity) openEntity(entity, showDetails);
  const country = event.target.closest('button[data-country]');
  const day = event.target.closest('button[data-timeline-day]');
  const clear = event.target.closest('#clear-history');
  if (country) filters.elements.country.value = country.dataset.country;
  if (day || clear) {
    filters.elements.start_date.value = day?.dataset.timelineDay ?? '';
    filters.elements.end_date.value = day?.dataset.timelineDay ?? '';
  }
  if (country || day || clear) refreshEvents({ changeFilters: true });
  if (event.target.closest('#more-events')) refreshEvents({ append: true });
  if (!event.target.closest('#source-popover, #freshness-button')) toggleFreshness(false);
});

function updateNavigation() {
  const active = location.hash || '#overview';
  for (const link of document.querySelectorAll('.navigation a')) {
    if (link.hash === active) link.setAttribute('aria-current', 'location');
    else link.removeAttribute('aria-current');
  }
}
window.addEventListener('hashchange', updateNavigation);
updateNavigation();

function showMapFallback() {
  select('#map-fallback').hidden = false;
  select('#map-area').classList.add('map-unavailable');
  select('#map-controls').hidden = true;
  select('#map-instructions').hidden = true;
}

import('./globe.js').then(({ createGlobe }) => {
  globe = createGlobe(select('#globe'), openMarker, showMapFallback);
  select('#map-controls').hidden = false;
  select('#map-instructions').hidden = false;
  select('#map-controls').addEventListener('click', (event) => {
    const control = event.target.closest('[data-map-control]');
    if (control) globe.control(control.dataset.mapControl);
  });
  globe.setEvents(mappedEvents, mapHours());
}).catch(showMapFallback);

refreshEvents();
refreshBriefing();
setInterval(() => {
  refreshEvents({ background: true });
  if (!document.hidden) refreshBriefing();
}, 90_000);
