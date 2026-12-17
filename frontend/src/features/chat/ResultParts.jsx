import { formatCell, formatSeconds, sqlTokens } from '@/utils/format';

import { Markdown } from './Markdown';

const CODE_LABELS = {
  FORBIDDEN_WRITE: 'Không cho phép ghi dữ liệu',
  FORBIDDEN_SCOPE: 'Ngoài phạm vi được xem',
  INVALID_SQL: 'Không tạo được truy vấn hợp lệ',
  QUERY_TIMEOUT: 'Truy vấn quá lâu',
  SESSION_NOT_OWNED: 'Phiên không thuộc về bạn',
  INTERNAL: 'Lỗi hệ thống',
};

export function SqlBlock({ sql, label = 'SQL đã chạy', open = false }) {
  return (
    <details className="sql-block" open={open}>
      <summary>{label}</summary>
      <pre>
        <code>
          {sqlTokens(sql).map((token, i) => (
            <span key={i} className={`sql-${token.kind}`}>
              {token.text}
            </span>
          ))}
        </code>
      </pre>
    </details>
  );
}

export function ResultTable({ preview, rowCount }) {
  if (!preview || preview.columns.length === 0) return null;
  const hidden = (rowCount ?? preview.rows.length) - preview.rows.length;
  return (
    <details className="result-table">
      <summary>Bảng kết quả ({rowCount ?? preview.rows.length} dòng)</summary>
      <div className="result-table__scroll">
        <table>
          <thead>
            <tr>
              {preview.columns.map((column) => (
                <th key={column}>{column}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {preview.rows.map((row, r) => (
              <tr key={r}>
                {row.map((cell, c) => (
                  <td key={c}>{formatCell(cell)}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {hidden > 0 && <p className="muted">… và {hidden} dòng nữa.</p>}
    </details>
  );
}

export function ResultCard({ result }) {
  const meta = [
    result.row_count != null && `${result.row_count} dòng`,
    result.latency_ms != null && formatSeconds(result.latency_ms),
  ].filter(Boolean);

  if (result.status !== 'ok') {
    return (
      <div className={`bubble bubble--refusal bubble--${result.status}`}>
        <div className="refusal__code">
          <span className="tag">{result.code}</span> {CODE_LABELS[result.code] || ''}
        </div>
        <p>{result.message}</p>
        {result.sql && <SqlBlock sql={result.sql} />}
        {meta.length > 0 && <div className="meta">{meta.join(' · ')}</div>}
      </div>
    );
  }
  return (
    <div className="bubble bubble--answer">
      <Markdown className="answer" text={result.answer} />
      {result.sql && <SqlBlock sql={result.sql} />}
      <ResultTable preview={result.preview} rowCount={result.row_count} />
      {meta.length > 0 && <div className="meta">{meta.join(' · ')}</div>}
    </div>
  );
}
