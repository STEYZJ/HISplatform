import { AppFrame } from "@/src/layout/AppFrame";
import { UserManagement } from "@/src/components/UserManagement";
import { useAuth } from "@/src/auth/AuthContext";
import { Navigate } from "react-router-dom";

export default function UsersPage() {
  const { isAdmin } = useAuth();
  if (!isAdmin) return <Navigate to="/" replace />;
  return (
    <AppFrame title="用户与权限" eyebrow="用户">
      <UserManagement />
    </AppFrame>
  );
}
