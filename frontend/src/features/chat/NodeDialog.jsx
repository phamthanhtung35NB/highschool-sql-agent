import { useEffect, useRef } from 'react';

import { SqlBlock } from './ResultParts';
import { DetailList, KIND_LABELS, Message, StateView, ToolCalls, ms, stepLabel } from './TraceParts';

// Dialog opened from a node of the trace: the whole graph on top (what ran is
// highlighted), the runs in order, then everything about the selected run.

const NODES = {
  load_context: [65, 110],
  guard: [195, 110],
  select_schema: [335, 110],
  agent: [485, 110],
  tools: [640, 110],
  respond: [485, 28],
  help: [195, 200],
  refuse: [560, 200],
};

// [from, to, svg path] — the edges of the compiled graph (app/agent/graph.py).
const EDGES = [
  ['load_context', 'guard', 'M120,110 L138,110'],
  ['guard', 'select_schema', 'M250,110 L278,110'],
  ['select_schema', 'agent', 'M390,110 L428,110'],
  ['guard', 'help', 'M195,125 L195,183'],
  ['guard', 'refuse', 'M228,125 L508,185'],
  ['agent', 'tools', 'M540,103 Q562,84 583,103'],
  ['tools', 'agent', 'M585,118 Q562,137 542,118'],
  ['agent', 'respond', 'M485,95 L485,45'],
  ['tools', 'refuse', 'M625,125 L592,183'],
];

function GraphDiagram({ path, selectedName, onPick }) {
  const counts = {};
  path.forEach((name) => (counts[name] = (counts[name] || 0) + 1));
  const taken = new Set(path.slice(1).map((name, i) => `${path[i]}>${name}`));
  return (
    <svg className="graph-svg" viewBox="0 0 710 225" role="img" aria-label="Sơ đồ graph của agent">
      <defs>
        {['idle', 'taken'].map((kind) => (
          <marker key={kind} id={`arrow-${kind}`} viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
            <path d="M0,0 L10,5 L0,10 z" className={`graph-arrow graph-arrow--${kind}`} />
          </marker>
        ))}
      </defs>
      {EDGES.map(([from, to, d]) => {
        const kind = taken.has(`${from}>${to}`) ? 'taken' : 'idle';
        return <path key={`${from}>${to}`} d={d} className={`graph-edge graph-edge--${kind}`} markerEnd={`url(#arrow-${kind})`} />;
      })}
      {Object.entries(NODES).map(([name, [x, y]]) => {
        const ran = counts[name] > 0;
        const classes = ['graph-node', ran ? 'graph-node--ran' : 'graph-node--idle', `graph-node--${name}`];
        if (name === selectedName) classes.push('graph-node--selected');
        return (
          <g
            key={name}
            className={classes.join(' ')}
            onClick={ran ? () => onPick(name) : undefined}
            role={ran ? 'button' : undefined}
            tabIndex={ran ? 0 : undefined}
            onKeyDown={ran ? (e) => e.key === 'Enter' && onPick(name) : undefined}
          >
            <rect x={x - 55} y={y - 15} width="110" height="30" rx="8" />
            <text x={x} y={y + 4} textAnchor="middle">
              {name}
            </text>
            {counts[name] > 1 && (
              <text x={x + 50} y={y - 18} textAnchor="end" className="graph-count">
                ×{counts[name]}
              </text>
            )}
          </g>
        );
      })}
    </svg>
  );
}

function LlmCall({ step, number, systemPrompt }) {
  const { sent = [], tools = [], content, tool_calls: toolCalls } = step.detail;
  const retry = step.name !== 'llm';
  const metrics = {
    tokens_in: step.detail.tokens_in,
    tokens_out: step.detail.tokens_out,
    load_ms: step.detail.load_ms,
    prompt_ms: step.detail.prompt_ms,
    generate_ms: step.detail.generate_ms,
  };
  return (
    <section className={`llm-call${step.status === 'error' ? ' llm-call--error' : ''}`}>
      <h4>
        {retry ? 'Gọi lại model sau lời nhắc' : `Lời gọi model ${number}`}
        <span className="muted small"> · {ms(step.duration_ms)}</span>
      </h4>
      <div className="llm-call__grid">
        <div>
          <h5>Gửi vào model ({sent.length} tin nhắn)</h5>
          {tools.length > 0 && (
            <div className="llm-tools small">
              Tool được gắn:{' '}
              {tools.map((t) => (
                <code key={t}>{t}</code>
              ))}
            </div>
          )}
          <ul className="io-messages">
            {sent.map((m, i) => (
              <Message
                key={i}
                message={m}
                systemPrompt={systemPrompt}
                highlight={retry && i === sent.length - 1 && m.type === 'human'}
              />
            ))}
          </ul>
        </div>
        <div>
          <h5>Model trả về</h5>
          {content && <div className="io-message io-message--ai io-message__text">{content}</div>}
          <ToolCalls calls={toolCalls} />
          {!content && !toolCalls?.length && <p className="muted small">Câu trả lời rỗng.</p>}
          <DetailList values={metrics} />
          {step.detail.error && <DetailList values={{ error: step.detail.error }} />}
        </div>
      </div>
    </section>
  );
}

// What select_schema chose: tables matched by the question (with the words that
// matched), tables named by a comment, tables added to join, and the joins.
// The chosen schema is drawn by SchemaChoice; the output column would repeat it.
function withoutSchema(output) {
  if (!output) return output;
  const { schema: _schema, ...rest } = output;
  return Object.keys(rest).length ? rest : { schema: 'xem phần "Bảng đưa vào prompt" ở trên' };
}

function SchemaChoice({ schema }) {
  if (!schema) return null;
  if (schema.mode === 'full') {
    return (
      <section className="trace-section">
        <h4>Schema đưa vào prompt</h4>
        <p className="small">Chế độ full: cả {schema.tables.length} bảng role được xem.</p>
      </section>
    );
  }
  const matched = Object.entries(schema.matched || {});
  return (
    <section className="trace-section schema-choice">
      <h4>
        Bảng đưa vào prompt: {schema.tables.length} / {schema.visible ?? '?'}
        {schema.fallback && <span className="muted small"> · không khớp gì, giữ mọi bảng</span>}
      </h4>
      <ul className="schema-list">
        {matched.map(([table, terms]) => (
          <li key={table}>
            <code className="schema-table schema-table--matched">{table}</code>
            <span className="muted small">khớp: {terms.slice(0, 4).join(', ')}</span>
          </li>
        ))}
        {(schema.referenced || []).map((table) => (
          <li key={table}>
            <code className="schema-table">{table}</code>
            <span className="muted small">được nhắc trong comment của bảng đã chọn</span>
          </li>
        ))}
        {(schema.added_for_joins || []).map((table) => (
          <li key={table}>
            <code className="schema-table">{table}</code>
            <span className="muted small">thêm để nối các bảng trên</span>
          </li>
        ))}
      </ul>
      {schema.joins?.length > 0 && (
        <>
          <div className="muted small">Cách nối (sinh từ khóa ngoại):</div>
          <ul className="schema-joins">
            {schema.joins.map((j) => (
              <li key={j}>
                <code>{j}</code>
              </li>
            ))}
          </ul>
        </>
      )}
    </section>
  );
}

function ChildStep({ step }) {
  const { sql, ...rest } = step.detail;
  return (
    <li className={`child-step${step.status === 'error' ? ' child-step--error' : ''}`}>
      <div className="child-step__head">
        <strong>{stepLabel(step)}</strong>
        <span className="muted small">
          {KIND_LABELS[step.kind]} · {ms(step.duration_ms)}
        </span>
      </div>
      <DetailList values={rest} />
      {sql && <SqlBlock sql={sql} label="SQL sau validator" open />}
    </li>
  );
}

export function NodeDialog({ trace, selected, onSelect, onClose }) {
  const ref = useRef(null);
  useEffect(() => {
    const dialog = ref.current;
    if (dialog && !dialog.open) dialog.showModal();
  }, []);

  const runs = trace.steps.map((step, index) => ({ step, index })).filter(({ step }) => step.kind === 'node');
  const position = runs.findIndex((r) => r.index === selected);
  const step = trace.steps[selected];
  const children = trace.steps
    .map((s, index) => ({ s, index }))
    .filter(({ s }) => s.parent === selected);
  const descendants = (parent) => trace.steps.filter((s) => s.parent === parent);
  const llmCalls = children.filter(({ s }) => s.kind === 'llm');
  const others = children.filter(({ s }) => s.kind !== 'llm');

  function pick(name) {
    const same = runs.filter((r) => r.step.name === name);
    if (same.length === 0) return;
    // Clicking the selected node again moves to its next run.
    const next = step.name === name ? same.find((r) => r.index > selected) || same[0] : same[0];
    onSelect(next.index);
  }

  return (
    <dialog
      ref={ref}
      className="node-dialog"
      onClose={onClose}
      onClick={(e) => e.target === ref.current && ref.current.close()}
    >
      <header className="node-dialog__head">
        <strong>Chi tiết node</strong>
        <button type="button" className="ghost" onClick={() => ref.current.close()}>
          Đóng
        </button>
      </header>

      <div className="node-dialog__body">
        <GraphDiagram path={trace.path} selectedName={step.name} onPick={pick} />

        <div className="run-strip">
          <button type="button" className="ghost" disabled={position <= 0} onClick={() => onSelect(runs[position - 1].index)}>
            ←
          </button>
          <ol>
            {runs.map((r, order) => (
              <li key={r.index}>
                <button
                  type="button"
                  className={`trace-node trace-node--${r.step.name}${r.index === selected ? ' active' : ''}${
                    r.step.status === 'error' ? ' trace-node--error' : ''
                  }`}
                  onClick={() => onSelect(r.index)}
                >
                  <span className="trace-node__count">{order + 1}</span>
                  {r.step.name}
                </button>
              </li>
            ))}
          </ol>
          <button
            type="button"
            className="ghost"
            disabled={position >= runs.length - 1}
            onClick={() => onSelect(runs[position + 1].index)}
          >
            →
          </button>
        </div>

        <h3 className="node-dialog__title">
          #{position + 1} {step.name}
          <span className="muted small">
            {' '}
            · bắt đầu ở {ms(step.start_ms)} · kéo dài {ms(step.duration_ms)}
            {step.status === 'error' && ' · lỗi'}
          </span>
        </h3>

        {step.name === 'select_schema' && <SchemaChoice schema={step.detail.output?.schema} />}

        {llmCalls.map(({ s, index }, i) => (
          <LlmCall key={index} step={s} number={i + 1} systemPrompt={trace.system_prompt} />
        ))}

        {others.length > 0 && (
          <section className="trace-section">
            <h4>Bước bên trong</h4>
            <ul className="child-steps">
              {others.map(({ s, index }) => (
                <li key={index} className="child-group">
                  <ul className="child-steps">
                    <ChildStep step={s} />
                    {descendants(index).map((d, i) => (
                      <ChildStep key={i} step={d} />
                    ))}
                  </ul>
                </li>
              ))}
            </ul>
          </section>
        )}

        <div className="io-columns">
          <StateView title="Input (state node nhận)" value={step.detail.input} />
          <StateView
            title="Output (state node cập nhật)"
            value={step.name === 'select_schema' ? withoutSchema(step.detail.output) : step.detail.output}
          />
        </div>
      </div>
    </dialog>
  );
}
