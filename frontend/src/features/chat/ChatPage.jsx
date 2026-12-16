import { useCallback, useEffect, useRef, useState } from 'react';

import { DEMO_ACCOUNTS, DEMO_PASSWORD, ROLE_LABELS, SUGGESTIONS } from '@/config/demo';
import { useAuth } from '@/context/AuthContext';
import { formatSeconds } from '@/utils/format';

import { chatApi } from './api';
import { LogPanel } from './LogPanel';
import { ResultCard } from './ResultParts';

function Waiting({ startedAt, onCancel }) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 500);
    return () => clearInterval(timer);
  }, []);
  return (
    <div className="bubble bubble--waiting">
      <span className="dot-pulse" aria-hidden="true" />
      Đang tra cứu… {formatSeconds(now - startedAt)}
      <button type="button" className="link" onClick={onCancel}>
        Hủy
      </button>
    </div>
  );
}

export default function ChatPage() {
  const { user, login } = useAuth();
  const [switching, setSwitching] = useState(false);
  const [showLogs, setShowLogs] = useState(true);
  const [sessions, setSessions] = useState([]);
  const [sessionId, setSessionId] = useState(null);
  const [messages, setMessages] = useState([]);
  const [selectedTurn, setSelectedTurn] = useState(null); // null: the latest turn
  const [draft, setDraft] = useState('');
  const [pending, setPending] = useState(null); // { question, startedAt, controller }
  const [error, setError] = useState('');
  const bottomRef = useRef(null);

  const refreshSessions = useCallback(async () => {
    const list = await chatApi.listSessions();
    setSessions(list);
    return list;
  }, []);

  // A new session is only a blank screen until the first question is sent: the
  // session is created on the server then, so empty sessions never pile up.
  const newSession = useCallback(() => {
    setSessionId(null);
    setMessages([]);
    setSelectedTurn(null);
    setError('');
  }, []);

  const openSession = useCallback(async (id) => {
    setSessionId(id);
    setSelectedTurn(null);
    setError('');
    try {
      setMessages(await chatApi.messages(id));
    } catch (err) {
      setError(err.message);
    }
  }, []);

  // First visit: reopen the latest session that has questions, or show a blank one.
  const started = useRef(false);
  useEffect(() => {
    if (started.current) return;
    started.current = true;
    refreshSessions()
      .then((list) => {
        const latest = list.find((s) => s.message_count > 0);
        if (latest) openSession(latest.session_id);
      })
      .catch((err) => setError(err.message));
  }, [refreshSessions, openSession]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [messages, pending]);

  // Sessions without questions (older versions created them up front) stay hidden.
  const visibleSessions = sessions.filter((s) => s.message_count > 0 || s.session_id === sessionId);

  async function ask(question) {
    const text = question.trim();
    if (!text || pending) return;
    const controller = new AbortController();
    setDraft('');
    setError('');
    setPending({ question: text, startedAt: Date.now(), controller });
    try {
      let id = sessionId;
      if (!id) {
        id = (await chatApi.createSession()).session_id;
        setSessionId(id);
      }
      const result = await chatApi.ask(id, text, controller.signal);
      setMessages((current) => [...current, { question: text, result }]);
      setSelectedTurn(null);
      refreshSessions();
    } catch (err) {
      setError(err.message);
      setDraft(text);
    } finally {
      setPending(null);
    }
  }

  return (
    <div className={showLogs ? 'chat-layout chat-layout--with-logs' : 'chat-layout'}>
      <aside className="sidebar">
        <button
          type="button"
          className="primary"
          onClick={newSession}
          disabled={Boolean(pending) || messages.length === 0}
          title={messages.length === 0 ? 'Phiên hiện tại chưa có câu hỏi' : undefined}
        >
          + Phiên mới
        </button>
        <nav className="session-list">
          {!sessionId && (
            <button type="button" className="session active">
              <span>Phiên mới</span>
              <small>chưa có câu hỏi</small>
            </button>
          )}
          {visibleSessions.map((s) => (
            <button
              key={s.session_id}
              type="button"
              className={s.session_id === sessionId ? 'session active' : 'session'}
              disabled={Boolean(pending)}
              onClick={() => openSession(s.session_id)}
            >
              <span>{s.title || 'Phiên mới'}</span>
              <small>{s.message_count} câu hỏi</small>
            </button>
          ))}
        </nav>
      </aside>

      <main className="chat">
        <header className="chat__head">
          <div>
            <div className="chat__who">
              <strong>{user.name}</strong>
              <span className={`role-pill role-pill--${user.role}`}>{ROLE_LABELS[user.role]}</span>
              <span className="muted">{user.username}</span>
            </div>
            <div className="muted small">{user.scope}</div>
          </div>
          <div className="chat__actions">
            <label className="role-switcher">
              <span className="muted small">Vai trò:</span>
              <select
                className="role-select"
                aria-label="Đổi vai trò tài khoản"
                value={user.username}
                disabled={switching}
                onChange={async (e) => {
                  const nextUsername = e.target.value;
                  if (nextUsername === user.username) return;
                  pending?.controller.abort();
                  setSwitching(true);
                  setError('');
                  try {
                    await login(nextUsername, DEMO_PASSWORD);
                  } catch (err) {
                    setError(err.message);
                  } finally {
                    setSwitching(false);
                  }
                }}
              >
                {DEMO_ACCOUNTS.map((acc) => (
                  <option key={acc.username} value={acc.username}>
                    {acc.title} ({acc.username})
                  </option>
                ))}
              </select>
            </label>
            <button
              type="button"
              className="ghost"
              onClick={() => setShowLogs((prev) => !prev)}
            >
              {showLogs ? 'Ẩn log' : 'Xem log'}
            </button>
          </div>
        </header>

        <section className="messages">
          {messages.length === 0 && !pending && (
            <div className="empty">
              <p>Hỏi bất cứ điều gì về dữ liệu của trường trong phạm vi của bạn.</p>
              <p className="muted small">{user.semester}</p>
            </div>
          )}
          {messages.map((m, i) => (
            <article key={i} className="exchange">
              <button
                type="button"
                className={
                  showLogs && i === (selectedTurn ?? messages.length - 1)
                    ? 'bubble bubble--question bubble--traced'
                    : 'bubble bubble--question'
                }
                title={showLogs ? 'Xem trace của lượt này' : undefined}
                onClick={() => setSelectedTurn(i)}
              >
                {m.question}
              </button>
              <ResultCard result={m.result} />
            </article>
          ))}
          {pending && (
            <article className="exchange">
              <div className="bubble bubble--question">{pending.question}</div>
              <Waiting startedAt={pending.startedAt} onCancel={() => pending.controller.abort()} />
            </article>
          )}
          {error && <p className="error">{error}</p>}
          <div ref={bottomRef} />
        </section>

        <footer className="composer">
          <div className="suggestions">
            {(SUGGESTIONS[user.role] || []).map((s) => (
              <button
                key={s.text}
                type="button"
                className={s.blocked ? 'chip chip--blocked' : 'chip'}
                title={s.blocked ? 'Câu hỏi minh họa: hệ thống sẽ từ chối' : undefined}
                disabled={Boolean(pending)}
                onClick={() => ask(s.text)}
              >
                {s.text}
              </button>
            ))}
          </div>
          <form
            onSubmit={(event) => {
              event.preventDefault();
              ask(draft);
            }}
          >
            <input
              value={draft}
              onChange={(e) => setDraft(e.target.value)}
              placeholder="Nhập câu hỏi…"
              maxLength={1000}
              disabled={Boolean(pending)}
            />
            <button type="submit" className="primary" disabled={!draft.trim() || Boolean(pending)}>
              Gửi
            </button>
          </form>
        </footer>
      </main>

      {showLogs && (
        <LogPanel
          messages={messages}
          pending={pending}
          selected={selectedTurn}
          onSelect={setSelectedTurn}
        />
      )}
    </div>
  );
}
