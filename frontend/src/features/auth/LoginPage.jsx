import { useState } from 'react';
import { Navigate } from 'react-router-dom';

import { DEMO_ACCOUNTS, DEMO_PASSWORD } from '@/config/demo';
import { useAuth } from '@/context/AuthContext';

export default function LoginPage() {
  const { user, login } = useAuth();
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [pending, setPending] = useState(null);
  const [error, setError] = useState('');

  if (user) return <Navigate to="/" replace />;

  async function signIn(name, secret) {
    setPending(name);
    setError('');
    try {
      await login(name, secret);
    } catch (err) {
      setError(err.message);
    } finally {
      setPending(null);
    }
  }

  return (
    <div className="login">
      <header className="login__head">
        <h1>Trợ lý tra cứu dữ liệu THPT</h1>
        <p>Hỏi bằng tiếng Việt, hệ thống tự tra cứu trong cơ sở dữ liệu theo đúng quyền của bạn.</p>
      </header>

      <section>
        <h2 className="login__label">Chọn vai trò để thử</h2>
        <div className="role-grid">
          {DEMO_ACCOUNTS.map((account) => (
            <button
              key={account.username}
              type="button"
              className={`role-card role-card--${account.role}`}
              disabled={pending !== null}
              onClick={() => signIn(account.username, DEMO_PASSWORD)}
            >
              <span className="role-card__badge">{account.username}</span>
              <strong>{account.title}</strong>
              <span className="role-card__sub">{account.subtitle}</span>
              <span className="role-card__scope">{account.scope}</span>
              {pending === account.username && <span className="role-card__wait">Đang đăng nhập…</span>}
            </button>
          ))}
        </div>
      </section>

      <form
        className="login__form"
        onSubmit={(event) => {
          event.preventDefault();
          signIn(username, password);
        }}
      >
        <h2 className="login__label">Hoặc đăng nhập bằng tài khoản khác</h2>
        <input
          value={username}
          onChange={(e) => setUsername(e.target.value)}
          placeholder="Tên đăng nhập (vd gv05, hs120)"
          autoComplete="username"
        />
        <input
          type="password"
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          placeholder="Mật khẩu"
          autoComplete="current-password"
        />
        <button type="submit" disabled={!username || !password || pending !== null}>
          Đăng nhập
        </button>
      </form>

      {error && <p className="login__error">{error}</p>}
    </div>
  );
}
