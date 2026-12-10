import './style.css';
import {
  categories, categoryInfo, escapeHtml, hasCoordinates, publicationLabel, sourceUrl, timeText, todayUtcDate,
} from './data.js';
import { entityLinks, openEntity, refreshBriefing, regionName, relatedEvidence, renderGeography } from './history.js';

const select = (selector) => document.querySelector(selector);
const filters = select('#filters');
const dialog = select('#event-dialog');
const detail = select('#event-detail');
const backButton = select('#back-detail');
const dialogKicker = select('#dialog-kicker');
const sourcePopover = select('#source-popover');
const freshnessButton = select('#freshness-button');
const notice = select('#request-notice');
const activeFiltersEl = select('#active-filters');
const resetFiltersBtn = select('#reset-filters');
const feedSearchInput = select('#feed-search');
const mapInstructions = select('#map-instructions');
const pageSize = 100;
const eventsById = new Map();
let events = [];
let mappedEvents = [];
let mapTruncated = false;
let nextOffset = null;
let freshness = null;
let freshnessFilter = 'all';
let freshnessError = false;
let refreshController;
let detailController;
let returnFocus;
let globe;
let detailHistory = [];
let currentDetail = null;

const today = todayUtcDate();
for (const id of ['#history-from', '#history-through', '#briefing-ending']) {
  const input = select(id);
  if (input) input.max = today;
}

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
  const badges = [];
  if (event.analysis_model) badges.push('<span class="meta-badge" title="Validated local AI excerpt">AI excerpt</span>');
  if (event.relationships?.length) badges.push(`<span class="meta-badge">${event.relationships.length} ${event.relationships.length === 1 ? 'link' : 'links'}</span>`);
  return `${categoryLabel(event.category)}<span>${escapeHtml(location || source?.name || 'Location unavailable')}</span>${badges.join('')}`;
}

function rankedEvents(list, max = list.length) {
  return [...list].sort((a, b) => b.significance - a.significance
    || Date.parse(b.published_at) - Date.parse(a.published_at)
    || a.id.localeCompare(b.id)).slice(0, max);
}

function renderActiveFilters() {
  const chips = [];
  const { category, hours, country, start_date: from, end_date: through, min_significance: minSig, order } = filters.elements;
  if (category.value) chips.push({ key: 'category', label: `Category: ${categoryInfo(category.value).label}` });
  if (country.value) chips.push({ key: 'country', label: `Jurisdiction: ${regionName(country.value)}` });
  if (from.value || through.value) {
    const range = from.value && through.value
      ? (from.value === through.value ? from.value : `${from.value} → ${through.value}`)
      : (from.value ? `From ${from.value}` : `Through ${through.value}`);
    chips.push({ key: 'dates', label: `UTC: ${range}` });
  } else if (hours.value !== '168') {
    chips.push({ key: 'hours', label: hours.selectedOptions[0]?.textContent || `${hours.value}h` });
  }
  if (minSig.value !== '0') chips.push({ key: 'min_significance', label: `Score ≥ ${minSig.value}` });
  if (order.value !== 'priority') chips.push({ key: 'order', label: 'Sort: Most recent' });

  const hasCustom = chips.length > 0 || feedSearchInput.value.trim() !== '';
  resetFiltersBtn.hidden = !hasCustom;
  activeFiltersEl.hidden = !chips.length;
  activeFiltersEl.innerHTML = chips.map(({ key, label }) => (
    `<button class="filter-chip" type="button" data-clear-filter="${escapeHtml(key)}">${escapeHtml(label)} <span aria-hidden="true">×</span></button>`
  )).join('');
}

function renderFreshness(error = freshnessError) {
  freshnessError = error;
  const state = error ? 'unavailable' : freshness?.state ?? 'unavailable';
  const labels = { fresh: 'Sources current', stale: 'Sources delayed', unavailable: 'Source status unavailable' };
  select('#freshness-label').textContent = labels[state] ?? labels.unavailable;
  freshnessButton.dataset.state = state;
  select('#last-collection').innerHTML = timeElement(freshness?.last_collection_at);

  const sources = freshness?.sources ?? [];
  const counts = { fresh: 0, stale: 0, unavailable: 0 };
  for (const source of sources) counts[source.state] = (counts[source.state] ?? 0) + 1;
  const filteredSources = sources.filter((source) => {
    if (freshnessFilter === 'issues') return source.state !== 'fresh';
    if (freshnessFilter === 'rolling') return source.rolling_feed;
    if (freshnessFilter === 'archive') return !source.rolling_feed;
    return true;
  });

  const tabs = sources.length ? `<div class="popover-tabs" role="tablist" aria-label="Filter sources">
    ${[
      ['all', `All (${sources.length})`],
      ['issues', `Delayed/Off (${counts.stale + counts.unavailable})`],
      ['archive', 'Dated archive'],
      ['rolling', 'Rolling'],
    ].map(([id, text]) => `<button type="button" class="popover-tab${freshnessFilter === id ? ' is-active' : ''}" data-freshness-tab="${id}">${text}</button>`).join('')}
  </div>` : '';

  sourcePopover.innerHTML = `<div class="popover-head">
      <h2>Source freshness</h2>
      ${sources.length ? `<p class="popover-counts">${counts.fresh} current · ${counts.stale} delayed · ${counts.unavailable} unavailable</p>` : ''}
    </div>
    ${tabs}
    ${error ? '<p class="popover-note">The latest check could not reach the published feed.</p>' : ''}
    ${filteredSources.length
      ? `<ul class="popover-list">${filteredSources.map((source) => `<li>
          <div class="popover-row-top">
            <span>${escapeHtml(source.name)}</span>
            <span class="coverage-badge ${source.rolling_feed ? 'is-rolling' : 'is-archive'}">${source.rolling_feed ? 'Rolling feed' : 'Dated archive'}</span>
          </div>
          <span class="popover-row-meta">${timeElement(source.last_success_at)} · ${escapeHtml(labels[source.state] ?? labels.unavailable)}</span>
        </li>`).join('')}</ul>`
      : `<p class="popover-note">${sources.length ? 'No sources match this filter.' : 'Source collection times will appear here when available.'}</p>`}
    ${freshness ? '<p class="popover-note">Freshness follows the collection schedule for each source. Rolling feeds retain only their latest provider snapshot.</p>' : ''}`;
}

function filteredFeedEvents() {
  const term = feedSearchInput.value.trim().toLowerCase();
  const order = filters.elements.order.value;
  const ordered = order === 'recent'
    ? [...events].sort((a, b) => Date.parse(b.published_at) - Date.parse(a.published_at) || b.significance - a.significance || a.id.localeCompare(b.id))
    : rankedEvents(events);
  if (!term) return ordered;
  return ordered.filter((event) => {
    const haystack = [
      event.headline,
      event.summary,
      event.location?.label,
      ...(event.sources ?? []).map((s) => s.name),
      ...(event.organizations ?? []),
      ...(event.countries ?? []).map(regionName),
    ].filter(Boolean).join(' ').toLowerCase();
    return haystack.includes(term);
  });
}

function renderEvents(availability = 'ready') {
  renderActiveFilters();
  const briefing = select('#briefing');
  const feed = select('#feed-events');
  const mapped = mappedEvents;
  const mappedList = select('#mapped-list');
  mappedList.hidden = !mapped.length;
  select('#mapped-events').innerHTML = rankedEvents(mapped).map((event) => detailButton(event)).join('');
  select('#map-count').textContent = `${mapped.length} mapped${mapTruncated ? ' · 500 cap' : ''}`;
  const mappedMetric = select('#metric-mapped');
  if (mappedMetric) mappedMetric.textContent = `${mapped.length}${mapTruncated ? '+' : ''} mapped`;
  globe?.setEvents(mapped, mapHours());

  const visibleFeed = filteredFeedEvents();
  const searchActive = feedSearchInput.value.trim() !== '';
  select('#feed-count').textContent = searchActive
    ? `${visibleFeed.length} matching of ${events.length} loaded`
    : (nextOffset === null
      ? `${events.length} ${events.length === 1 ? 'development' : 'developments'}`
      : `${events.length} loaded · more available`);

  if (!events.length) {
    const neverPublished = freshness?.state === 'unavailable' && !freshness.last_collection_at;
    const messages = {
      loading: ['Checking published developments…', 'Checking published developments…'],
      unavailable: ['The published feed could not be reached.', 'Use Refresh to check for published intelligence again.'],
      ready: neverPublished
        ? ['No briefing is available yet.', 'Published developments will appear here after the first collection.']
        : ['No developments match these filters.', 'No developments match these filters. Widen the window or reset filters to restore the full view.'],
    };
    const [brief, list] = messages[availability];
    briefing.innerHTML = `<p class="empty-message">${brief}</p>`;
    feed.innerHTML = `<div class="empty-state"><p class="empty-message">${list}</p>${
      availability === 'ready' && !neverPublished ? '<button class="control" type="button" id="empty-reset">Reset filters</button>' : ''
    }</div>`;
    return;
  }

  briefing.innerHTML = `<ol class="brief-list">${rankedEvents(events, 5).map((event) => `
    <li><button type="button" class="brief-event" data-event-id="${escapeHtml(event.id)}">
      <span class="brief-top">${categoryLabel(event.category)}<span class="score" title="Significance ${event.significance} of 100">${event.significance}<span> / 100</span></span></span>
      <span class="brief-title">${escapeHtml(event.headline)}</span>
      <span class="brief-summary">${escapeHtml(event.summary)}</span>
      <span class="brief-time">${escapeHtml(event.sources[0]?.name ?? '')} · ${publicationLabel(event.published_precision)} ${timeElement(event.published_at, event.published_precision)}</span>
    </button></li>`).join('')}</ol>`;

  if (!visibleFeed.length) {
    feed.innerHTML = `<p class="empty-message">No loaded developments match “${escapeHtml(feedSearchInput.value.trim())}”.</p>${
      nextOffset === null ? '' : '<div class="feed-actions"><button class="control" id="more-events" type="button">Load more developments</button></div>'
    }`;
    return;
  }

  feed.innerHTML = `<ul class="feed-list">${visibleFeed.map((event) => `<li>${detailButton(event, true)}</li>`).join('')}</ul>${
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
  const currentToday = todayUtcDate();
  if ((fromDate && throughDate && fromDate > throughDate) || (throughDate && throughDate > currentToday) || (fromDate && fromDate > currentToday)) {
    notice.textContent = 'Historical dates must be ordered and cannot extend past today (UTC).';
    notice.hidden = false;
    return;
  }
  filters.elements.hours.disabled = Boolean(fromDate || throughDate);
  renderActiveFilters();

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
  if (append) {
    const moreBtn = select('#more-events');
    if (moreBtn) moreBtn.disabled = true;
  }

  try {
    const mapQuery = new URLSearchParams(query);
    mapQuery.set('offset', '0');
    mapQuery.set('limit', '500');
    mapQuery.set('mapped_only', 'true');
    const load = async (params) => {
      const response = await fetch(`/api/events?${params}`, { signal: controller.signal, cache: 'no-cache' });
      if (!response.ok) {
        const err = new Error(response.status === 422 ? 'Invalid filter parameters' : 'Feed unavailable');
        err.status = response.status;
        throw err;
      }
      return response.json();
    };
    const summarize = async () => {
      const response = await fetch(`/api/geography?${query}`, { signal: controller.signal, cache: 'no-cache' });
      return response.ok ? response.json() : null;
    };
    const [result, mapResult, geography] = await Promise.all([
      load(query),
      append ? null : load(mapQuery),
      append ? null : summarize().catch(() => null),
    ]);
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
    if (geography) {
      renderGeography(geography, {
        activeCategory: filters.elements.category.value,
        activeCountry: filters.elements.country.value,
        activeFrom: fromDate,
        activeThrough: throughDate,
      });
    }
    freshness = result.freshness;
    renderFreshness(false);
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
    if (error?.status === 422) {
      notice.textContent = 'Check filter selections. Historical dates must be ordered and current or past.';
      notice.hidden = false;
      renderEvents('ready');
      return;
    }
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
    const status = link.status ?? 'verified';
    const related = eventsById.get(event_id);
    const proof = relatedEvidence(link);
    return `<li><button class="text-button" type="button" data-event-id="${escapeHtml(event_id)}">${escapeHtml(related?.headline ?? 'Open related record')} <span aria-hidden="true">›</span></button>
      <p class="subtle"><span class="status-tag status-${escapeHtml(status)}">${escapeHtml(status)}</span>${basis ? ` ${escapeHtml(basis)}` : ''}</p>
      ${proof ? `<ul class="relation-proof">${proof}</ul>` : ''}</li>`;
  }).join('');
  const entities = entityLinks(event);
  const factors = (event.score_factors ?? []).map(({ criterion, points }) =>
    `<li><span>${escapeHtml(criterion)}</span><span class="factor-points">${points >= 0 ? '+' : ''}${escapeHtml(points)} pts</span></li>`).join('');
  const analysisSource = event.sources.find((source) => source.source_id === event.analysis_source_id);
  const location = event.location;
  const precisionLabels = { exact: 'provider-reported point', regional: 'regional accuracy', country: 'country-level coverage' };
  const precision = precisionLabels[location?.precision];
  const locale = location ? `${escapeHtml(location.label)}${precision ? ` (${escapeHtml(precision)})` : ''}` : 'Unavailable';
  const coords = hasCoordinates(event) ? ` · ${location.latitude.toFixed(2)}°, ${location.longitude.toFixed(2)}°` : '';
  const locateBtn = hasCoordinates(event)
    ? `<button class="control locate-btn" type="button" data-focus-event="${escapeHtml(event.id)}">Center on Global View</button>`
    : '';
  const interpretation = [event.why_it_matters ? `<h4>Why it matters</h4><p>${escapeHtml(event.why_it_matters)}</p>` : '', event.analysis ? `<h4>Source excerpt</h4><p>${escapeHtml(event.analysis)}</p>` : ''].join('');
  return `<div class="detail-meta">${categoryLabel(event.category)}<span class="score">${event.significance}<span> / 100 significance</span></span></div>
    <h2 id="detail-title" tabindex="-1">${escapeHtml(event.headline)}</h2>
    ${locateBtn ? `<div class="detail-actions">${locateBtn}</div>` : ''}
    ${detailSection('Source facts', `<p>${escapeHtml(event.summary)}</p>`)}
    ${detailSection(event.analysis_model ? 'AI interpretation' : 'Interpretation', interpretation
      ? `${event.analysis_model ? `<p class="ai-attribution"><span class="status-tag status-ai">Model-generated</span> ${escapeHtml(event.analysis_model)}${analysisSource ? ` · grounded in ${escapeHtml(analysisSource.name)}` : ''}</p>` : ''}${interpretation}`
      : '<p class="subtle">No AI interpretation has been published.</p>')}
    ${detailSection('Event record', `<dl>
      <dt>Location</dt><dd>${locale}${coords}</dd>
      <dt>Evidence</dt><dd>${escapeHtml(evidence)}</dd>
      <dt>${publicationLabel(event.published_precision)}</dt><dd>${timeElement(event.published_at, event.published_precision)}</dd>
      <dt>Collected</dt><dd>${timeElement(event.collected_at)}</dd>
      <dt>Updated</dt><dd>${timeElement(event.updated_at)}</dd>
      ${event.organizations.length ? `<dt>Organizations</dt><dd>${escapeHtml(event.organizations.join(', '))}</dd>` : ''}
      ${event.countries.length ? `<dt>Jurisdictions</dt><dd>${escapeHtml(event.countries.map(regionName).join(', '))}</dd>` : ''}
    </dl>`)}
    ${factors ? detailSection('Significance breakdown', `<ul class="factor-list">${factors}</ul>`) : ''}
    ${detailSection('Original sources', `<ul class="detail-sources">${sources}</ul>`)}
    ${entities ? detailSection('Connected entities', `<ul class="detail-links">${entities}</ul>`) : ''}
    ${detailSection('Related developments', relationships ? `<ul class="detail-links">${relationships}</ul>` : '<p class="subtle">No linked developments have been published.</p>')}`;
}

function showDetails(html, trigger, { kicker = 'RECORD', pushHistory = false, eventId = null } = {}) {
  const fromInsideDialog = Boolean(trigger?.closest?.('#event-dialog'));
  if (!dialog.open) {
    detailHistory = [];
    currentDetail = null;
    returnFocus = trigger || document.activeElement;
    dialog.showModal();
  } else if (pushHistory && currentDetail && fromInsideDialog) {
    detailHistory.push(currentDetail);
  } else if (!fromInsideDialog) {
    detailHistory = [];
  }
  currentDetail = { html, kicker, eventId };
  globe?.selectEvent(eventId);
  dialogKicker.textContent = kicker;
  backButton.hidden = detailHistory.length === 0;
  detail.innerHTML = html;
  detail.scrollTop = 0;
  select('#detail-title').focus({ preventScroll: true });
}

async function openEvent(id, trigger) {
  detailController?.abort();
  const pushHistory = Boolean(trigger?.closest?.('#event-dialog'));
  let event = eventsById.get(id);
  if (event) {
    showDetails(eventDetails(event), trigger, { kicker: 'RECORD', pushHistory, eventId: event.id });
    return;
  }
  const controller = new AbortController();
  detailController = controller;
  showDetails('<h2 id="detail-title" tabindex="-1">Intelligence record</h2><p role="status">Loading development…</p>', trigger, {
    kicker: 'RECORD', pushHistory, eventId: id,
  });
  try {
    const response = await fetch(`/api/events/${encodeURIComponent(id)}`, { signal: controller.signal });
    if (!response.ok) throw new Error('Event unavailable');
    event = await response.json();
    if (!controller.signal.aborted) {
      eventsById.set(event.id, event);
      showDetails(eventDetails(event), trigger, { kicker: 'RECORD', pushHistory: false, eventId: event.id });
    }
  } catch {
    if (!controller.signal.aborted) showDetails('<h2 id="detail-title" tabindex="-1">Development unavailable</h2><p>This record could not be loaded.</p>', trigger, {
      kicker: 'RECORD', pushHistory: false,
    });
  }
}

function openMarker(members, trigger) {
  if (members.length === 1) {
    openEvent(members[0].id, trigger);
    return;
  }
  detailController?.abort();
  showDetails(`<h2 id="detail-title" tabindex="-1">${members.length} developments</h2><p class="subtle">These source locations overlap at this zoom level.</p><div class="cluster-events">${rankedEvents(members).map((event) => detailButton(event)).join('')}</div>`, trigger, {
    kicker: 'CLUSTER', eventId: members[0]?.id ?? null,
  });
}

function toggleFreshness(open) {
  sourcePopover.hidden = !open;
  freshnessButton.setAttribute('aria-expanded', String(open));
}

function resetAllFilters() {
  filters.elements.category.value = '';
  filters.elements.hours.value = '168';
  filters.elements.hours.disabled = false;
  filters.elements.country.value = '';
  filters.elements.start_date.value = '';
  filters.elements.end_date.value = '';
  filters.elements.min_significance.value = '0';
  filters.elements.order.value = 'priority';
  feedSearchInput.value = '';
  refreshEvents({ changeFilters: true });
}

filters.addEventListener('change', () => refreshEvents({ changeFilters: true }));
filters.addEventListener('submit', (event) => event.preventDefault());
feedSearchInput.addEventListener('input', () => renderEvents());
resetFiltersBtn.addEventListener('click', resetAllFilters);
select('#briefing-period').addEventListener('change', () => refreshBriefing());
select('#briefing-ending').addEventListener('change', () => refreshBriefing());
select('#refresh').addEventListener('click', () => { refreshEvents(); refreshBriefing({ noCache: true }); });
select('#close-detail').addEventListener('click', () => dialog.close());
backButton.addEventListener('click', () => {
  const previous = detailHistory.pop();
  if (!previous) return;
  currentDetail = previous;
  globe?.selectEvent(previous.eventId ?? null);
  dialogKicker.textContent = previous.kicker;
  backButton.hidden = detailHistory.length === 0;
  detail.innerHTML = previous.html;
  detail.scrollTop = 0;
  select('#detail-title')?.focus({ preventScroll: true });
});
dialog.addEventListener('close', () => {
  detailController?.abort();
  detailHistory = [];
  currentDetail = null;
  globe?.selectEvent(null);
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
  if (event.key === '/' && !dialog.open && !['INPUT', 'SELECT', 'TEXTAREA'].includes(document.activeElement?.tagName)) {
    event.preventDefault();
    feedSearchInput.focus();
  }
});
document.addEventListener('click', (event) => {
  const tab = event.target.closest('button[data-freshness-tab]');
  if (tab) {
    freshnessFilter = tab.dataset.freshnessTab;
    renderFreshness();
    return;
  }
  const focusBtn = event.target.closest('button[data-focus-event]');
  if (focusBtn) {
    const target = eventsById.get(focusBtn.dataset.focusEvent);
    if (target && hasCoordinates(target)) {
      dialog.close();
      select('#global-view')?.scrollIntoView({ behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth', block: 'nearest' });
      globe?.focus(target.location.latitude, target.location.longitude, target.id);
    }
    return;
  }
  const filterCountryBtn = event.target.closest('button[data-filter-country]');
  if (filterCountryBtn) {
    filters.elements.country.value = filterCountryBtn.dataset.filterCountry;
    dialog.close();
    refreshEvents({ changeFilters: true });
    return;
  }
  if (event.target.closest('#empty-reset')) {
    resetAllFilters();
    return;
  }
  const button = event.target.closest('button[data-event-id]');
  if (button) openEvent(button.dataset.eventId, button);
  const entity = event.target.closest('button[data-entity]');
  if (entity) openEntity(entity, showDetails);

  const chip = event.target.closest('button[data-clear-filter]');
  if (chip) {
    const key = chip.dataset.clearFilter;
    if (key === 'dates') {
      filters.elements.start_date.value = '';
      filters.elements.end_date.value = '';
      filters.elements.hours.disabled = false;
    } else if (key === 'hours') {
      filters.elements.hours.value = '168';
    } else if (key === 'min_significance') {
      filters.elements.min_significance.value = '0';
    } else if (key === 'order') {
      filters.elements.order.value = 'priority';
    } else if (filters.elements[key]) {
      filters.elements[key].value = '';
    }
    refreshEvents({ changeFilters: true });
    return;
  }

  const filterCat = event.target.closest('button[data-filter-category]');
  if (filterCat) {
    const nextCat = filters.elements.category.value === filterCat.dataset.filterCategory ? '' : filterCat.dataset.filterCategory;
    filters.elements.category.value = nextCat;
    refreshEvents({ changeFilters: true });
    return;
  }

  const country = event.target.closest('button[data-country]');
  const day = event.target.closest('button[data-timeline-day]');
  const clear = event.target.closest('#clear-history');
  if (country) {
    filters.elements.country.value = filters.elements.country.value === country.dataset.country ? '' : country.dataset.country;
  }
  if (day) {
    const sameDay = filters.elements.start_date.value === day.dataset.timelineDay
      && filters.elements.end_date.value === day.dataset.timelineDay;
    filters.elements.start_date.value = sameDay ? '' : day.dataset.timelineDay;
    filters.elements.end_date.value = sameDay ? '' : day.dataset.timelineDay;
  }
  if (clear) {
    filters.elements.start_date.value = '';
    filters.elements.end_date.value = '';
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

function updateReadout(members) {
  if (!mapInstructions) return;
  if (!members?.length) {
    mapInstructions.textContent = 'Drag to rotate · Scroll to zoom · Arrow keys navigate';
    return;
  }
  const rep = members[0];
  const cat = categoryInfo(rep.category).label;
  if (members.length > 1) {
    mapInstructions.textContent = `Cluster (${members.length}) · Lead: ${cat} · ${rep.headline} · ${rep.significance}/100`;
    return;
  }
  const lat = rep.location.latitude.toFixed(2);
  const lon = rep.location.longitude.toFixed(2);
  mapInstructions.textContent = `${cat} · ${rep.headline} · ${lat}°, ${lon}° · ${rep.significance}/100`;
}

import('./globe.js').then(({ createGlobe }) => {
  globe = createGlobe(select('#globe'), openMarker, showMapFallback, updateReadout);
  select('#map-controls').hidden = false;
  select('#map-instructions').hidden = false;
  select('#map-controls').addEventListener('click', (event) => {
    const control = event.target.closest('[data-map-control]');
    if (!control) return;
    const spinning = globe.control(control.dataset.mapControl);
    const spinBtn = select('[data-map-control="spin"]');
    if (spinBtn) spinBtn.setAttribute('aria-pressed', String(Boolean(spinning)));
  });
  globe.setEvents(mappedEvents, mapHours());
}).catch(showMapFallback);

refreshEvents();
refreshBriefing();
setInterval(() => {
  refreshEvents({ background: true });
  if (!document.hidden) refreshBriefing();
}, 90_000);
