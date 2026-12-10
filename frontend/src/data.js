export const categories = {
  security: { label: 'Conflict & security', color: '#e48787' },
  'global-affairs': { label: 'Global affairs', color: '#e3acbf' },
  government: { label: 'Government & politics', color: '#8eace7' },
  spending: { label: 'Government spending', color: '#d1c07b' },
  economics: { label: 'Economic indicators', color: '#8cc5a5' },
  infrastructure: { label: 'Energy & infrastructure', color: '#dda478' },
  science: { label: 'Science & technology', color: '#bca1e7' },
  environment: { label: 'Environment', color: '#87bfc1' },
  markets: { label: 'Financial markets', color: '#a4b8d7' },
  legislation: { label: 'Legislation', color: '#b3b9e5' },
  trade: { label: 'International trade', color: '#a0ac77' },
  transportation: { label: 'Transportation', color: '#b7a69b' },
};

export function categoryInfo(category) {
  return Object.hasOwn(categories, category)
    ? categories[category]
    : { label: 'Other', color: '#acb0b7' };
}

export function escapeHtml(value) {
  return String(value ?? '').replace(/[&<>"']/g, (char) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  })[char]);
}

const dateFormatter = new Intl.DateTimeFormat(undefined, {
  year: 'numeric', month: 'short', day: 'numeric', timeZone: 'UTC',
});
const timeFormatter = new Intl.DateTimeFormat(undefined, {
  year: 'numeric', month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit', timeZone: 'UTC',
});

export function timeText(value, precision = 'instant') {
  const date = new Date(value ?? '');
  if (Number.isNaN(date.getTime())) return 'Unavailable';
  if (precision === 'date' || precision === 'observation-date') return dateFormatter.format(date);
  return `${timeFormatter.format(date)} UTC`;
}

export function publicationLabel(precision) {
  if (precision === 'observation-date') return 'Observation date';
  return precision === 'event-time' ? 'Event time' : 'Published';
}

export function hasCoordinates(event) {
  const location = event.location;
  return Number.isFinite(location?.latitude) && Math.abs(location.latitude) <= 90
    && Number.isFinite(location.longitude) && Math.abs(location.longitude) <= 180;
}

export function sourceUrl(value) {
  try {
    const url = new URL(value);
    if (url.protocol === 'https:' || url.protocol === 'http:') return url.href;
  } catch {
    // Some source records may carry a citation without a link.
  }
  return null;
}

export function todayUtcDate() {
  return new Date().toISOString().slice(0, 10);
}
