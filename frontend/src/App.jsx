import { Navigate, Route, Routes } from 'react-router-dom';

import { useAuth } from '@/context/AuthContext';
import LoginPage from '@/features/auth/LoginPage';

function RequireAuth({ children }) {
  const { user, loading } = useAuth();
  if (loading) return <div className="center muted">Đang tải…</div>;
  if (!user) return <Navigate to="/dang-nhap" replace />;
  return children;
}

export default function App() {
  return (
    <Routes>
      <Route path="/dang-nhap" element={<LoginPage />} />
      <Route
        path="/"
        element={
          <RequireAuth>
            <p className="center muted">Đăng nhập thành công.</p>
          </RequireAuth>
        }
      />
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
}
