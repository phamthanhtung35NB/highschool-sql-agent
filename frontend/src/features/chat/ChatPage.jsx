import { useCallback, useEffect, useRef, useState } from 'react';

import { ROLE_LABELS, SUGGESTIONS } from '@/config/demo';
import { useAuth } from '@/context/AuthContext';
import { formatSeconds } from '@/utils/format';

import { chatApi } from './api';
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
  const { user, logout } = useAuth();
  const [sessions, setSessions] = useState([]);
  const [sessionId, setSessionId] = useState(null);
  const [messages, setMessages] = useState([]);
  const [draft, setDraft] = useState('');
  const [pending, setPending] = useState(null); // { question, startedAt, controller }
  const [error, setError] = useState('');
  const bottomRef = useRef(null);

  const refreshSessions = useCallback(async () => {
    const list = await chatApi.listSessions();
    setSessions(list);
    return list;
  }, []);

  const newSession = useCallback(async () => {
    const created = await chatApi.createSession();
    await refreshSessions();
    setSessionId(created.session_id);
    setMessages([]);
  }, [refreshSessions]);

  const openSession = useCallback(async (id) => {
    setSessionId(id);
    setError('');
    try {
      setMessages(await chatApi.messages(id));
    } catch (err) {
      setError(err.message);
    }
  }, []);

  // First visit: reopen the latest session or start one. The ref keeps React's
  // development double-run from creating two sessions.
  const started = useRef(false);
  useEffect(() => {
    if (started.current) return;
    started.current = true;
    refreshSessions()
      .then((list) => (list.length ? openSession(list[0].session_id) : newSession()))
      .catch((err) => setError(err.message));
  }, [refreshSessions, openSession, newSession]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [messages, pending]);


  async function ask(question) {
    const text = question.trim();
    if (!text || pending || !sessionId) return;
    const controller = new AbortController();
    setDraft('');
    setError('');
    setPending({ question: text, startedAt: Date.now(), controller });
    try {
      const result = await chatApi.ask(sessionId, text, controller.signal);
      setMessages((current) => [...current, { question: text, result }]);
      refreshSessions();
    } catch (err) {
      setError(err.message);
      setDraft(text);
    } finally {
      setPending(null);
    }
  }

  return (
    <div className="chat-layout">
      <aside className="sidebar">
        <button type="button" className="primary" onClick={() => newSession()} disabled={Boolean(pending)}>
          + Phiên mới
        </button>
        <nav className="session-list">
          {sessions.map((s) => (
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
          <button type="button" className="ghost" onClick={logout}>
            Đổi vai trò
          </button>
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
              <div className="bubble bubble--question">{m.question}</div>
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
    </div>
  );
}
