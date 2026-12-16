import { useEffect, useMemo, useRef, useState } from 'react';

import { formatSeconds } from '@/utils/format';

import { SqlBlock } from './ResultParts';

// Draws the trace the backend records for each turn (result.trace): summary,
// path through the graph and a waterfall of timed steps. Nothing is inferred here.

const KIND_LABELS = {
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
};

const MS_KEYS = new Set(['load_ms', 'prompt_ms', 'generate_ms']);

function ms(value) {
  if (value == null) return '—';
  return value < 1000 ? `${value} ms` : formatSeconds(value);
}

function percent(part, total) {
  return total > 0 ? Math.round((part / total) * 100) : 0;
}

function stepLabel(step) {
  if (step.kind === 'node') return step.name;
  if (step.kind === 'guard') return `guard: ${step.detail.intent}`;
  if (step.kind === 'llm') return step.name === 'llm' ? 'LLM' : 'LLM (sau nhắc)';
  if (step.kind === 'db') return 'postgres';
  return step.name;
}

function depthOf(steps, index) {
  let depth = 0;
  let parent = steps[index].parent;
  while (parent != null && depth < 6) {
    depth += 1;
    parent = steps[parent].parent;
  }
  return depth;
}

const STATE_LABELS = {
  user_id: 'user_id (từ JWT)',
  role: 'role (từ JWT)',
  session_id: 'session_id',
  intent: 'intent',
  retry_count: 'Số lần sửa SQL',
  nudge_count: 'Số lần nhắc',
  last_row_count: 'Số dòng',
  error: 'Lỗi',
  last_preview: 'Kết quả (xem trước)',
};

const MESSAGE_LABELS = { human: 'Người hỏi', ai: 'Model', tool: 'Tool', system: 'Hệ thống' };

function Summary({ trace }) {
  const other = Math.max(trace.total_ms - trace.llm_ms - trace.db_ms, 0);
  const parts = [
    { key: 'llm', label: 'LLM', value: trace.llm_ms },
    { key: 'db', label: 'Database', value: trace.db_ms },
    { key: 'other', label: 'Còn lại', value: other },
  ];
  const stats = [
    ['Gọi LLM', trace.llm_calls],
    ['Token vào / ra', `${trace.tokens_in} / ${trace.tokens_out}`],
    ['Câu SQL đã chạy', trace.sql_runs],
    ['SQL lỗi', trace.sql_errors],
    ['Lần nhắc model', trace.nudges],
  ];
  return (
    <section className="trace-summary">
      <div className="trace-summary__total">
        <span className="muted small">Tổng thời gian</span>
        <strong>{ms(trace.total_ms)}</strong>
      </div>
      <div className="trace-share" aria-label="Tỉ lệ thời gian">
        {parts.map((p) => (
          <span
            key={p.key}
            className={`trace-share__part trace-share__part--${p.key}`}
            style={{ width: `${percent(p.value, trace.total_ms)}%` }}
          />
        ))}
      </div>
      <div className="trace-legend small">
        {parts.map((p) => (
          <span key={p.key}>
            <i className={`trace-dot trace-dot--${p.key}`} />
            {p.label} {ms(p.value)} ({percent(p.value, trace.total_ms)}%)
          </span>
        ))}
      </div>
      <dl className="trace-stats">
        {stats.map(([label, value]) => (
          <div key={label}>
            <dt className="muted small">{label}</dt>
            <dd>{value}</dd>
          </div>
        ))}
      </dl>
    </section>
  );
}

// Each node in the order it ran; a chip opens that node's step in the waterfall.
function Path({ steps, open, onOpen }) {
  const nodes = steps.map((step, index) => ({ step, index })).filter(({ step }) => step.kind === 'node');
  return (
    <section className="trace-section">
      <h4>Đường đi qua graph</h4>
      <ol className="trace-path">
        {nodes.map(({ step, index }, order) => (
          <li key={index}>
            <button
              type="button"
              className={`trace-node trace-node--${step.name}${open === index ? ' active' : ''}${
                step.status === 'error' ? ' trace-node--error' : ''
              }`}
              title="Xem input và output của node"
              onClick={() => onOpen(open === index ? null : index)}
            >
              <span className="trace-node__count">{order + 1}</span>
              {step.name}
            </button>
          </li>
        ))}
      </ol>
      <p className="muted small trace-hint">Bấm một node để xem input và output.</p>
    </section>
  );
}

function Message({ message }) {
  const label = message.type === 'tool' ? `Tool ${message.tool}` : MESSAGE_LABELS[message.type] || message.type;
  return (
    <li className={`io-message io-message--${message.type}`}>
      <span className="io-message__who">{label}</span>
      {message.content && <div className="io-message__text">{message.content}</div>}
      {message.tool_calls?.map((call, i) => (
        <div key={i} className="io-message__call">
          gọi <code>{call.name}</code>
          {call.args?.sql ? (
            <SqlBlock sql={call.args.sql} label="SQL" open />
          ) : (
            <code className="io-json">{JSON.stringify(call.args)}</code>
          )}
        </div>
      ))}
    </li>
  );
}

function StateView({ title, value }) {
  if (!value || Object.keys(value).length === 0) {
    return (
      <div className="io-block">
        <h5>{title}</h5>
        <p className="muted small">Không có.</p>
      </div>
    );
  }
  const { messages, messages_total: total, profile, result, last_sql: lastSql, previous_sql: previousSql, ...fields } =
    value;
  return (
    <div className="io-block">
      <h5>{title}</h5>
      {messages?.length > 0 && (
        <>
          <div className="muted small">
            {total ? `Tin nhắn của lượt này (${messages.length}/${total} trong phiên)` : 'Tin nhắn thêm vào'}
          </div>
          <ul className="io-messages">
            {messages.map((m, i) => (
              <Message key={i} message={m} />
            ))}
          </ul>
        </>
      )}
      {Object.keys(fields).length > 0 && (
        <dl>
          {Object.entries(fields).map(([key, v]) => (
            <div key={key}>
              <dt>{STATE_LABELS[key] || key}</dt>
              <dd>
                <DetailValue name={key} value={v} />
              </dd>
            </div>
          ))}
        </dl>
      )}
      {profile && (
        <dl>
          {Object.entries(profile).map(([key, v]) => (
            <div key={key}>
              <dt>profile.{key}</dt>
              <dd>{Array.isArray(v) ? v.join(', ') : String(v)}</dd>
            </div>
          ))}
        </dl>
      )}
      {lastSql && <SqlBlock sql={lastSql} label="last_sql" />}
      {previousSql && <SqlBlock sql={previousSql} label="previous_sql (lượt trước)" />}
      {result && (
        <dl>
          {Object.entries(result)
            .filter(([key]) => key !== 'sql')
            .map(([key, v]) => (
              <div key={key}>
                <dt>result.{key}</dt>
                <dd>
                  <DetailValue name={key} value={v} />
                </dd>
              </div>
            ))}
        </dl>
      )}
      {result?.sql && <SqlBlock sql={result.sql} label="result.sql" />}
    </div>
  );
}

function DetailValue({ name, value }) {
  if (MS_KEYS.has(name)) return ms(value);
  if (typeof value === 'boolean') return value ? 'có' : 'không';
  if (typeof value === 'object') return <code>{JSON.stringify(value)}</code>;
  return String(value);
}

function StepDetail({ step }) {
  const { sql, tool_calls: toolCalls, input, output, ...rest } = step.detail;
  const entries = Object.entries(rest).filter(([, v]) => v !== null && v !== undefined);
  return (
    <div className="trace-detail">
      <div className="muted small">
        {KIND_LABELS[step.kind]} · bắt đầu ở {ms(step.start_ms)} · kéo dài {ms(step.duration_ms)}
      </div>
      {entries.length > 0 && (
        <dl>
          {entries.map(([key, value]) => (
            <div key={key}>
              <dt>{DETAIL_LABELS[key] || key}</dt>
              <dd>
                <DetailValue name={key} value={value} />
              </dd>
            </div>
          ))}
        </dl>
      )}
      {toolCalls?.map((call, i) => (
        <div key={i}>
          <div className="small">
            Model gọi tool <code>{call.name}</code>
          </div>
          {call.args?.sql ? (
            <SqlBlock sql={call.args.sql} label="SQL model viết" open />
          ) : (
            <code>{JSON.stringify(call.args)}</code>
          )}
        </div>
      ))}
      {sql && <SqlBlock sql={sql} label="SQL sau validator" open />}
      {step.kind === 'node' && (
        <>
          <StateView title="Input (state node nhận)" value={input} />
          <StateView title="Output (state node cập nhật)" value={output} />
        </>
      )}
    </div>
  );
}

function Waterfall({ trace, open, setOpen }) {
  const rows = useRef({});
  useEffect(() => {
    if (open != null) rows.current[open]?.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
  }, [open]);
  const total = Math.max(trace.total_ms, 1);
  return (
    <section className="trace-section">
      <h4>Dòng thời gian</h4>
      <ul className="waterfall">
        {trace.steps.map((step, index) => {
          const left = (step.start_ms / total) * 100;
          const width = Math.max((step.duration_ms / total) * 100, 0.8);
          const isOpen = open === index;
          return (
            <li key={index} ref={(el) => (rows.current[index] = el)}>
              <button
                type="button"
                className={`waterfall__row${step.status === 'error' ? ' waterfall__row--error' : ''}${
                  isOpen ? ' active' : ''
                }`}
                aria-expanded={isOpen}
                onClick={() => setOpen(isOpen ? null : index)}
              >
                <span
                  className={`waterfall__label waterfall__label--${step.kind}`}
                  style={{ paddingLeft: `${depthOf(trace.steps, index) * 10}px` }}
                  title={stepLabel(step)}
                >
                  {stepLabel(step)}
                </span>
                <span className="waterfall__track">
                  <span
                    className={`waterfall__bar waterfall__bar--${step.kind}`}
                    style={{ left: `${Math.min(left, 99.2)}%`, width: `${Math.min(width, 100 - left)}%` }}
                  />
                </span>
                <span className="waterfall__ms">{ms(step.duration_ms)}</span>
              </button>
              {isOpen && <StepDetail step={step} />}
            </li>
          );
        })}
      </ul>
    </section>
  );
}

function TraceView({ trace }) {
  const [open, setOpen] = useState(null);
  return (
    <>
      <Summary trace={trace} />
      <Path steps={trace.steps} open={open} onOpen={setOpen} />
      <Waterfall trace={trace} open={open} setOpen={setOpen} />
    </>
  );
}

function Elapsed({ startedAt }) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 500);
    return () => clearInterval(timer);
  }, []);
  return <strong>{formatSeconds(now - startedAt)}</strong>;
}

export function LogPanel({ messages, pending, selected, onSelect }) {
  const last = messages.length - 1;
  const index = pending ? null : (selected ?? last);
  const current = index != null && index >= 0 ? messages[index] : null;
  const trace = current?.result?.trace;

  const options = useMemo(
    () => messages.map((m, i) => ({ value: i, label: `${i + 1}. ${m.question}` })),
    [messages],
  );

  return (
    <aside className="log-panel" aria-label="Trace của lượt hỏi">
      <header className="log-panel__head">
        <strong>Trace</strong>
        {options.length > 0 && !pending && (
          <select
            className="role-select trace-turn"
            aria-label="Chọn lượt hỏi"
            value={index ?? last}
            onChange={(e) => onSelect(Number(e.target.value))}
          >
            {options.map((o) => (
              <option key={o.value} value={o.value}>
                {o.label}
              </option>
            ))}
          </select>
        )}
      </header>

      <div className="log-panel__body">
        {pending ? (
          <div className="log-empty">
            <p>
              Đang xử lý… <Elapsed startedAt={pending.startedAt} />
            </p>
            <p className="muted small">Trace hiện khi lượt này kết thúc.</p>
          </div>
        ) : !current ? (
          <div className="log-empty">
            <p>Chưa có lượt hỏi nào trong phiên này.</p>
            <p className="muted small">Gửi một câu hỏi để xem các bước agent đã chạy.</p>
          </div>
        ) : !trace ? (
          <div className="log-empty">
            <p>Lượt này chưa có trace.</p>
            <p className="muted small">Các lượt hỏi trước khi có tính năng trace không lưu bước chạy.</p>
          </div>
        ) : (
          <TraceView key={index} trace={trace} />
        )}
      </div>

      {trace && !pending && (
        <footer className="log-panel__foot muted small">
          <span title={trace.model}>{trace.model}</span>
          {current.result.request_id && <span>#{current.result.request_id.slice(0, 8)}</span>}
        </footer>
      )}
    </aside>
  );
}
