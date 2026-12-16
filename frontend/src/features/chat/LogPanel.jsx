import { useEffect, useMemo, useState } from 'react';

import { formatSeconds } from '@/utils/format';

import { NodeDialog } from './NodeDialog';
import { SqlBlock } from './ResultParts';
import { DetailList, KIND_LABELS, ToolCalls, depthOf, ms, percent, stepLabel } from './TraceParts';

// Draws the trace the backend records for each turn (result.trace): summary,
// path through the graph and a waterfall of timed steps. Nothing is inferred here.
// Nodes open a dialog with the graph and their input and output.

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

// Each node in the order it ran; a chip opens the node dialog.
function Path({ steps, onOpen }) {
  const nodes = steps.map((step, index) => ({ step, index })).filter(({ step }) => step.kind === 'node');
  return (
    <section className="trace-section">
      <h4>Đường đi qua graph</h4>
      <ol className="trace-path">
        {nodes.map(({ step, index }, order) => (
          <li key={index}>
            <button
              type="button"
              className={`trace-node trace-node--${step.name}${step.status === 'error' ? ' trace-node--error' : ''}`}
              title="Xem chi tiết node"
              onClick={() => onOpen(index)}
            >
              <span className="trace-node__count">{order + 1}</span>
              {step.name}
            </button>
          </li>
        ))}
      </ol>
      <p className="muted small trace-hint">Bấm một node để xem sơ đồ graph, input và output.</p>
    </section>
  );
}

function StepDetail({ step }) {
  const { sql, tool_calls: toolCalls, sent: _sent, tools: _tools, content, ...rest } = step.detail;
  return (
    <div className="trace-detail">
      <div className="muted small">
        {KIND_LABELS[step.kind]} · bắt đầu ở {ms(step.start_ms)} · kéo dài {ms(step.duration_ms)}
      </div>
      <DetailList values={rest} />
      {content && <div className="io-message io-message--ai io-message__text">{content}</div>}
      <ToolCalls calls={toolCalls} />
      {sql && <SqlBlock sql={sql} label="SQL sau validator" open />}
      {step.kind === 'llm' && <p className="muted small">Mở node cha để xem toàn bộ tin nhắn gửi vào model.</p>}
    </div>
  );
}

function Waterfall({ trace, onOpenNode }) {
  const [open, setOpen] = useState(null);
  const total = Math.max(trace.total_ms, 1);
  return (
    <section className="trace-section">
      <h4>Dòng thời gian</h4>
      <ul className="waterfall">
        {trace.steps.map((step, index) => {
          const left = (step.start_ms / total) * 100;
          const width = Math.max((step.duration_ms / total) * 100, 0.8);
          const isOpen = open === index;
          const isNode = step.kind === 'node';
          return (
            <li key={index}>
              <button
                type="button"
                className={`waterfall__row${step.status === 'error' ? ' waterfall__row--error' : ''}${
                  isOpen ? ' active' : ''
                }`}
                aria-expanded={isNode ? undefined : isOpen}
                title={isNode ? 'Mở chi tiết node' : undefined}
                onClick={() => (isNode ? onOpenNode(index) : setOpen(isOpen ? null : index))}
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
              {isOpen && !isNode && <StepDetail step={step} />}
            </li>
          );
        })}
      </ul>
    </section>
  );
}

function TraceView({ trace }) {
  const [node, setNode] = useState(null); // step index shown in the dialog
  return (
    <>
      <Summary trace={trace} />
      <Path steps={trace.steps} onOpen={setNode} />
      <Waterfall trace={trace} onOpenNode={setNode} />
      {node != null && (
        <NodeDialog trace={trace} selected={node} onSelect={setNode} onClose={() => setNode(null)} />
      )}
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
