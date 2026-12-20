export function rankingPeriod(period, streamStart, now = new Date()) {
  const start = new Date(now);
  const end = new Date(now);
  start.setHours(0, 0, 0, 0);
  end.setHours(0, 0, 0, 0);
  if (period === 'stream') return { start: streamStart, end: Infinity };
  if (period === 'week') {
    start.setDate(start.getDate() - (start.getDay() + 6) % 7);
    end.setTime(start.getTime());
    end.setDate(end.getDate() + 7);
  } else {
    start.setDate(1);
    end.setMonth(end.getMonth() + 1, 1);
  }
  return { start: start.getTime() / 1000, end: end.getTime() / 1000 };
}

function comparable(row) {
  return row.rating_scale && (row.rating_scale !== 10 || row.review) ? row.rating * 66 / row.rating_scale : 11 + (row.rating - 1) * 55 / 9;
}

export function rankedRows(rows, { start, end }) {
  const date = (row) => row.rated_at || row.finished_at;
  return rows.filter((row) => row.rating != null && date(row) >= start && date(row) < end)
    .sort((a, b) => comparable(b) - comparable(a) || date(a) - date(b) || a.id.localeCompare(b.id));
}
