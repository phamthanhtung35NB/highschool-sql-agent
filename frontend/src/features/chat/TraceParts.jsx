import { formatSeconds } from '@/utils/format';

import { SqlBlock } from './ResultParts';

// Shared pieces of the trace panel and the node dialog.

export const KIND_LABELS = {
  node: 'Node',
  guard: 'Guard',
  llm: 'LLM',
  tool: 'Tool',
  validator: 'Validator',
  db: 'PostgreSQL',
};

const DETAIL_LABELS = {
  intent: 'Phân loại',
  rule: 'Luật',
  denied: 'Từ chối',
  message: 'Thông báo',
  messages: 'Số tin nhắn gửi model',
  tokens_in: 'Token vào',
  tokens_out: 'Token ra',
  load_ms: 'Nạp model',
  prompt_ms: 'Đọc prompt',
  generate_ms: 'Sinh câu trả lời',
  answer_chars: 'Độ dài trả lời (ký tự)',
  args: 'Tham số',
  rows: 'Số dòng',
  columns: 'Số cột',
  truncated: 'Bị cắt ở 100 dòng',
  error: 'Mã lỗi',
  detail: 'Chi tiết lỗi',
  user_id: 'user_id (từ JWT)',
  role: 'role (từ JWT)',
  session_id: 'session_id',
  retry_count: 'Số lần sửa SQL',
  nudge_count: 'Số lần nhắc',
  last_row_count: 'Số dòng',
  last_preview: 'Kết quả (xem trước)',
};

const MS_KEYS = new Set(['load_ms', 'prompt_ms', 'generate_ms']);

const MESSAGE_LABELS = { human: 'Người hỏi', ai: 'Model', tool: 'Tool', system: 'System prompt' };

export function ms(value) {
  if (value == null) return '—';
  return value < 1000 ? `${value} ms` : formatSeconds(value);
}

export function percent(part, total) {
  return total > 0 ? Math.round((part / total) * 100) : 0;
}

export function stepLabel(step) {
  if (step.kind === 'node') return step.name;
  if (step.kind === 'guard') return `guard: ${step.detail.intent}`;
  if (step.kind === 'llm') return step.name === 'llm' ? 'LLM' : 'LLM (sau nhắc)';
  if (step.kind === 'db') return 'postgres';
  return step.name;
}

export function depthOf(steps, index) {
  let depth = 0;
  let parent = steps[index].parent;
  while (parent != null && depth < 6) {
    depth += 1;
    parent = steps[parent].parent;
  }
  return depth;
}

function Value({ name, value }) {
  if (MS_KEYS.has(name)) return ms(value);
  if (typeof value === 'boolean') return value ? 'có' : 'không';
  if (value !== null && typeof value === 'object') return <code className="io-json">{JSON.stringify(value)}</code>;
  return String(value);
}

// Key/value list; `prefix` labels nested objects (profile., result.).
export function DetailList({ values, prefix = '' }) {
  const entries = Object.entries(values || {}).filter(([, v]) => v !== null && v !== undefined);
  if (entries.length === 0) return null;
  return (
    <dl className="kv">
      {entries.map(([key, value]) => (
        <div key={key}>
          <dt>{prefix ? `${prefix}${key}` : DETAIL_LABELS[key] || key}</dt>
          <dd>{Array.isArray(value) && value.every((v) => typeof v === 'string') ? value.join(', ') : <Value name={key} value={value} />}</dd>
        </div>
      ))}
    </dl>
  );
}

export function ToolCalls({ calls, label = 'SQL model viết' }) {
  return (calls || []).map((call, i) => (
    <div key={i} className="io-message__call">
      gọi tool <code>{call.name}</code>
      {call.args?.sql ? (
        <SqlBlock sql={call.args.sql} label={label} open />
      ) : (
        <code className="io-json">{JSON.stringify(call.args)}</code>
      )}
    </div>
  ));
}

export function Message({ message, systemPrompt, highlight }) {
  const label =
    message.type === 'tool' ? `Tool ${message.tool}` : MESSAGE_LABELS[message.type] || message.type;
  return (
    <li className={`io-message io-message--${message.type}${highlight ? ' io-message--nudge' : ''}`}>
      <span className="io-message__who">
        {label}
        {highlight && ' · lời nhắc của hệ thống'}
      </span>
      {message.type === 'system' ? (
        <details className="io-system">
          <summary>{message.chars?.toLocaleString('vi-VN')} ký tự — bấm để xem toàn bộ</summary>
          <pre>{systemPrompt || 'Không lưu system prompt cho lượt này.'}</pre>
        </details>
      ) : (
        message.content && <div className="io-message__text">{message.content}</div>
      )}
      <ToolCalls calls={message.tool_calls} label="SQL" />
    </li>
  );
}

// State a node received (input) or the update it returned (output).
export function StateView({ title, value }) {
  if (!value || Object.keys(value).length === 0) {
    return (
      <div className="io-block">
        <h5>{title}</h5>
        <p className="muted small">Không có.</p>
      </div>
    );
  }
  const {
    messages,
    messages_total: total,
    profile,
    result,
    last_sql: lastSql,
    previous_sql: previousSql,
    ...fields
  } = value;
  const { sql: resultSql, ...resultFields } = result || {};
  return (
    <div className="io-block">
      <h5>{title}</h5>
      {messages?.length > 0 && (
        <>
          <div className="muted small">
            {total ? `Tin nhắn của lượt này (${messages.length}/${total} trong phiên)` : 'Tin nhắn thêm vào state'}
          </div>
          <ul className="io-messages">
            {messages.map((m, i) => (
              <Message key={i} message={m} />
            ))}
          </ul>
        </>
      )}
      <DetailList values={fields} />
      {profile && <DetailList values={profile} prefix="profile." />}
      {lastSql && <SqlBlock sql={lastSql} label="last_sql" />}
      {previousSql && <SqlBlock sql={previousSql} label="previous_sql (lượt trước)" />}
      {result && <DetailList values={resultFields} prefix="result." />}
      {resultSql && <SqlBlock sql={resultSql} label="result.sql" />}
    </div>
  );
}
