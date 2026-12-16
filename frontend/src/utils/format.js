const numberFormat = new Intl.NumberFormat('vi-VN', { maximumFractionDigits: 2 });

export function formatCell(value) {
  if (value === null || value === undefined) return '—';
  if (typeof value === 'number') return numberFormat.format(value);
  return String(value);
}

export function formatSeconds(ms) {
  if (ms < 100) return 'dưới 0,1 giây';
  return `${(ms / 1000).toLocaleString('vi-VN', { maximumFractionDigits: 1 })} giây`;
}

const SQL_KEYWORDS = new Set(
  (
    'select from where join left right inner outer on and or not in is null as group by order ' +
    'having limit offset distinct case when then else end with union all between like ilike ' +
    'asc desc filter over partition count sum avg min max round coalesce extract current_date'
  ).split(' '),
);

// Splits SQL into tokens for light highlighting; no HTML strings are built.
export function sqlTokens(sql) {
  const parts = sql.match(/'[^']*'|\d+(?:\.\d+)?|\w+|\s+|./g) || [];
  return parts.map((text) => {
    if (text.startsWith("'")) return { text, kind: 'string' };
    if (/^\d/.test(text)) return { text, kind: 'number' };
    if (SQL_KEYWORDS.has(text.toLowerCase())) return { text, kind: 'keyword' };
    return { text, kind: 'plain' };
  });
}
