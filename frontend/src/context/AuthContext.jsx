import { createContext, useCallback, useContext, useEffect, useMemo, useState } from 'react';

import { fetchJson, getToken, setToken } from '@/config/api';

const AuthContext = createContext(null);

export function AuthProvider({ children }) {
  const [user, setUser] = useState(null);
  const [loading, setLoading] = useState(Boolean(getToken()));

  const loadMe = useCallback(async () => {
    if (!getToken()) {
      setUser(null);
      setLoading(false);
      return;
    }
    try {
      setUser(await fetchJson('/me'));
    } catch {
      setToken(null);
      setUser(null);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadMe();
    const expired = () => setUser(null);
    window.addEventListener('hsa:session-expired', expired);
    return () => window.removeEventListener('hsa:session-expired', expired);
  }, [loadMe]);

  const login = useCallback(
    async (username, password) => {
      const data = await fetchJson('/auth/login', { method: 'POST', body: { username, password } });
      setToken(data.access_token);
      setLoading(true);
      await loadMe();
    },
    [loadMe],
  );

  const logout = useCallback(() => {
    setToken(null);
    setUser(null);
  }, []);

  const value = useMemo(() => ({ user, loading, login, logout }), [user, loading, login, logout]);
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth() {
  const context = useContext(AuthContext);
  if (!context) throw new Error('useAuth must be used inside AuthProvider');
  return context;
}
