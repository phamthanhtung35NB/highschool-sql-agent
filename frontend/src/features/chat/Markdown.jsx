// Minimal Markdown for model answers: paragraphs, **bold**, `code`, lists, tables and
// headings. Builds React elements (never HTML strings), so model output cannot inject
// markup. Anything it does not recognise is shown as plain text.

const TABLE_RULE = /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/;
const BULLET = /^\s*[-*•]\s+/;
const NUMBERED = /^\s*\d+[.)]\s+/;
const HEADING = /^\s*#{1,4}\s+/;

function inline(text, keyPrefix) {
  const parts = text.split(/(\*\*[^*]+\*\*|`[^`]+`)/g);
  return parts.map((part, i) => {
    const key = `${keyPrefix}-${i}`;
    if (part.startsWith('**') && part.endsWith('**') && part.length > 4) {
      return <strong key={key}>{part.slice(2, -2)}</strong>;
    }
    if (part.startsWith('`') && part.endsWith('`') && part.length > 2) {
      return <code key={key}>{part.slice(1, -1)}</code>;
    }
    return part;
  });
}

function cells(line) {
  return line
    .trim()
    .replace(/^\|/, '')
    .replace(/\|$/, '')
    .split('|')
    .map((c) => c.trim());
}

function blocks(text) {
  const lines = text.replace(/\r\n/g, '\n').split('\n');
  const out = [];
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (!line.trim()) {
      i += 1;
    } else if (line.trim().startsWith('|') && TABLE_RULE.test(lines[i + 1] || '')) {
      const head = cells(line);
      const rows = [];
      i += 2;
      while (i < lines.length && lines[i].trim().startsWith('|')) {
        rows.push(cells(lines[i]));
        i += 1;
      }
      out.push({ type: 'table', head, rows });
    } else if (BULLET.test(line) || NUMBERED.test(line)) {
      const ordered = NUMBERED.test(line);
      const pattern = ordered ? NUMBERED : BULLET;
      const items = [];
      while (i < lines.length && pattern.test(lines[i])) {
        items.push(lines[i].replace(pattern, ''));
        i += 1;
      }
      out.push({ type: ordered ? 'ol' : 'ul', items });
    } else if (HEADING.test(line)) {
      out.push({ type: 'heading', text: line.replace(HEADING, '') });
      i += 1;
    } else {
      const para = [];
      while (
        i < lines.length &&
        lines[i].trim() &&
        !BULLET.test(lines[i]) &&
        !NUMBERED.test(lines[i]) &&
        !HEADING.test(lines[i]) &&
        !(lines[i].trim().startsWith('|') && TABLE_RULE.test(lines[i + 1] || ''))
      ) {
        para.push(lines[i]);
        i += 1;
      }
      out.push({ type: 'p', lines: para });
    }
  }
  return out;
}

export function Markdown({ text, className }) {
  if (!text) return null;
  return (
    <div className={className ? `md ${className}` : 'md'}>
      {blocks(text).map((block, b) => {
        const key = `b${b}`;
        if (block.type === 'table') {
          return (
            <div key={key} className="md-table-wrap">
              <table className="md-table">
                <thead>
                  <tr>
                    {block.head.map((h, c) => (
                      <th key={c}>{inline(h, `${key}h${c}`)}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {block.rows.map((row, r) => (
                    <tr key={r}>
                      {row.map((cell, c) => (
                        <td key={c}>{inline(cell, `${key}r${r}c${c}`)}</td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          );
        }
        if (block.type === 'ul' || block.type === 'ol') {
          const List = block.type;
          return (
            <List key={key}>
              {block.items.map((item, n) => (
                <li key={n}>{inline(item, `${key}i${n}`)}</li>
              ))}
            </List>
          );
        }
        if (block.type === 'heading') {
          return (
            <p key={key} className="md-heading">
              {inline(block.text, key)}
            </p>
          );
        }
        return (
          <p key={key}>
            {block.lines.map((l, n) => (
              <span key={n}>
                {n > 0 && <br />}
                {inline(l, `${key}l${n}`)}
              </span>
            ))}
          </p>
        );
      })}
    </div>
  );
}
