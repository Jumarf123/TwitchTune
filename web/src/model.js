export function totalScore(criteria, scores, textEnabled = true, maximum = 69) {
  const keys = criteria.map(([key]) => key).filter((key) => key !== 'text' || textEnabled);
  if (!keys.length || keys.some((key) => !Number.isInteger(scores[key]) || scores[key] < 1 || scores[key] > 6)) return null;
  const divisor = keys.length * 6;
  return Math.floor((maximum * keys.reduce((total, key) => total + scores[key], 0) + divisor / 2) / divisor);
}

export function clock(seconds) {
  const whole = Math.max(0, Math.floor(Number(seconds) || 0));
  return Math.floor(whole / 60) + ':' + String(whole % 60).padStart(2, '0');
}

export function rating(row) {
  return row?.rating == null ? '' : row.rating + '/' + (row.rating_scale || 10);
}

export function draftFor(row) {
  const review = row?.review;
  return {
    mode: review?.mode === 'beat' ? 'beat' : 'track',
    track: review?.version === 1 ? review.scores : {},
    beat: review?.mode === 'beat' ? review.scores : {},
    textEnabled: review?.version === 1 ? review.text_enabled : row?.textDefault ?? true,
    comment: row?.comment || '',
  };
}

export function trackName(row) {
  return row?.track || row?.title || 'Без названия';
}

export function relevantMatch(row, query) {
  const term = query.trim().toLocaleLowerCase('ru');
  return !term || [row.title, row.track].some((value) => value?.toLocaleLowerCase('ru').includes(term));
}
