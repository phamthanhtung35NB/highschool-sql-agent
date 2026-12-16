import { fetchJson } from '@/config/api';

export const chatApi = {
  listSessions: () => fetchJson('/sessions'),
  createSession: () => fetchJson('/sessions', { method: 'POST' }),
  messages: (sessionId) => fetchJson(`/sessions/${encodeURIComponent(sessionId)}/messages`),
  ask: (sessionId, message, signal) =>
    fetchJson('/chat', { method: 'POST', body: { session_id: sessionId, message }, signal }),
};
