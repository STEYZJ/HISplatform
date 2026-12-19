import { useState } from "react";
import { useSearchParams } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { RiAddLine, RiEditLine, RiGroupLine } from "@remixicon/react";
import { api, toast } from "@/lib/api";
import { useAuth } from "@/src/auth/AuthContext";
import { Button } from "@/components/base/buttons/button";
import { Input } from "@/components/base/input/input";
import { Modal, ModalBody, ModalFooter, ModalHeader } from "@/components/base/modal/modal";
import { Select, SelectItem } from "@/components/base/select/select";
import { Table, TableBody, TableCell, TableColumn, TableHeader, TableRow } from "@/components/base/table/table";
import { EmptyState, ErrorState, SectionHeader, Surface } from "@/src/components/ui";
import { Tag } from "@/src/components/Tag";
import { tagLabel } from "@/lib/tags";
import { formatDate } from "@/lib/format";
import type { AuthUser, UserRole } from "@/types";

export function UserManagement() {
  const { isAdmin, user: current, passwordHint } = useAuth();
  const queryClient = useQueryClient();
  const [addOpen, setAddOpen] = useState(false);
  const [editTarget, setEditTarget] = useState<AuthUser | null>(null);
  const [username, setUsername] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [password, setPassword] = useState("");
  const [role, setRole] = useState<UserRole>("researcher");
  const [active, setActive] = useState("active");
  const [busy, setBusy] = useState(false);

  const { data, isLoading, isError, error, refetch } = useQuery({ queryKey: ["users"], queryFn: api.users, enabled: isAdmin });
  const users = data?.items || [];
  const [searchParams] = useSearchParams();
  const addRequested = isAdmin && searchParams.get("add") === "1";
  const [prevAddRequested, setPrevAddRequested] = useState(false);
  if (prevAddRequested !== addRequested) {
    setPrevAddRequested(addRequested);
    if (addRequested) {
      setUsername("");
      setDisplayName("");
      setPassword("");
      setRole("researcher");
      setActive("active");
      setAddOpen(true);
    }
  }

  if (!isAdmin) return null;

  const resetForm = () => {
    setUsername("");
    setDisplayName("");
    setPassword("");
    setRole("researcher");
    setActive("active");
  };

  const create = async () => {
    setBusy(true);
    try {
      await api.createUser({ username: username.trim(), display_name: displayName.trim(), password, role });
      toast("用户已创建");
      setAddOpen(false);
      resetForm();
      queryClient.invalidateQueries({ queryKey: ["users"] });
      queryClient.invalidateQueries({ queryKey: ["team-users"] });
    } catch (error) {
      toast(`创建失败：${(error as Error).message}`);
    } finally {
      setBusy(false);
    }
  };

  const save = async () => {
    if (!editTarget?.id) return;
    setBusy(true);
    try {
      await api.updateUser(editTarget.id, {
        display_name: displayName.trim(),
        role,
        is_active: active === "active",
        ...(password ? { password } : {}),
      });
      toast("用户已更新");
      setEditTarget(null);
      resetForm();
      queryClient.invalidateQueries({ queryKey: ["users"] });
      queryClient.invalidateQueries({ queryKey: ["team-users"] });
    } catch (error) {
      toast(`更新失败：${(error as Error).message}`);
    } finally {
      setBusy(false);
    }
  };

  const openEdit = (item: AuthUser) => {
    setEditTarget(item);
    setDisplayName(item.display_name);
    setRole(item.role);
    setActive(item.is_active ? "active" : "inactive");
    setPassword("");
  };

  return (
    <Surface id="users">
      <SectionHeader
        title={<span className="inline-flex items-center gap-2"><RiGroupLine className="size-5 text-accent-400" />账号列表</span>}
        subtitle={`${users.length} 个账号；管理员可添加用户、调整角色和停用账号`}
        actions={<Button size="small" leadingIcon={RiAddLine} onClick={() => { resetForm(); setAddOpen(true); }}>添加用户</Button>}
      />
      <div className="mt-4">
        {isError ? (
          <ErrorState title="加载用户失败" error={error} onRetry={() => refetch()} />
        ) : isLoading ? (
          <div className="py-16 text-center text-body-regular text-text-tertiary">加载用户…</div>
        ) : users.length ? (
          <div className="overflow-x-auto">
            <Table aria-label="用户列表" containerClassName="w-full">
              <TableHeader>
                <TableColumn isRowHeader>用户</TableColumn>
                <TableColumn>角色</TableColumn>
                <TableColumn>状态</TableColumn>
                <TableColumn className="text-right">实验</TableColumn>
                <TableColumn className="text-right">数据集</TableColumn>
                <TableColumn className="text-right">最近登录</TableColumn>
                <TableColumn>操作</TableColumn>
              </TableHeader>
              <TableBody>
                {users.map((item) => (
                  <TableRow key={item.id ?? item.username} id={String(item.id ?? item.username)}>
                    <TableCell>
                      <div className="text-body-medium text-text-primary">{item.display_name || item.username}</div>
                      <div className="font-mono text-caption-2-regular text-text-tertiary">@{item.username}{item.id === current?.id ? " · 当前用户" : ""}</div>
                    </TableCell>
                    <TableCell><Tag domain="user_role" value={item.role} /></TableCell>
                    <TableCell><Tag domain="account_status" value={item.is_active ? "active" : "inactive"} /></TableCell>
                    <TableCell className="text-right font-mono text-caption-1-medium text-text-secondary">{item.run_count ?? 0}</TableCell>
                    <TableCell className="text-right font-mono text-caption-1-medium text-text-secondary">{item.dataset_count ?? 0}</TableCell>
                    <TableCell className="text-right text-caption-1-medium text-text-tertiary">{formatDate(item.last_login_at)}</TableCell>
                    <TableCell><Button size="small" variant="secondary" leadingIcon={RiEditLine} onClick={() => openEdit(item)}>编辑</Button></TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
        ) : (
          <EmptyState
            icon={<RiGroupLine className="size-6" />}
            title="还没有用户"
            description="添加第一个账号并分配角色。"
            action={<Button leadingIcon={RiAddLine} onClick={() => { resetForm(); setAddOpen(true); }}>添加用户</Button>}
          />
        )}
      </div>

      <Modal isOpen={addOpen} onOpenChange={(open) => { if (!open) setAddOpen(false); }}>
        <ModalHeader title="添加用户" description="新用户默认需要用户名和至少 8 位密码。" />
        <ModalBody>
          <div className="flex flex-col gap-3">
            <Input label="用户名" value={username} onChange={setUsername} placeholder="登录名" />
            <Input label="显示名称" value={displayName} onChange={setDisplayName} placeholder="例如 张三" />
            <Input label="初始密码" type="password" value={password} onChange={setPassword} placeholder="至少 8 位" hint={passwordHint} />
            <Select label="角色" selectedKey={role} onSelectionChange={(key) => setRole(String(key) as UserRole)}>
              <SelectItem id="admin">{tagLabel("user_role", "admin")}</SelectItem>
              <SelectItem id="researcher">{tagLabel("user_role", "researcher")}</SelectItem>
              <SelectItem id="viewer">{tagLabel("user_role", "viewer")}</SelectItem>
            </Select>
          </div>
        </ModalBody>
        <ModalFooter>
          <Button variant="secondary" onClick={() => setAddOpen(false)} disabled={busy}>取消</Button>
          <Button onClick={create} disabled={busy || !username.trim() || password.length < 8}>{busy ? "创建中…" : "创建用户"}</Button>
        </ModalFooter>
      </Modal>

      <Modal isOpen={Boolean(editTarget)} onOpenChange={(open) => { if (!open) setEditTarget(null); }}>
        <ModalHeader title={`编辑用户 · ${editTarget?.username || ""}`} description="调整角色、启用状态或重置密码。" />
        <ModalBody>
          <div className="flex flex-col gap-3">
            <Input label="显示名称" value={displayName} onChange={setDisplayName} />
            <Select label="角色" selectedKey={role} onSelectionChange={(key) => setRole(String(key) as UserRole)}>
              <SelectItem id="admin">{tagLabel("user_role", "admin")}</SelectItem>
              <SelectItem id="researcher">{tagLabel("user_role", "researcher")}</SelectItem>
              <SelectItem id="viewer">{tagLabel("user_role", "viewer")}</SelectItem>
            </Select>
            <Select label="状态" selectedKey={active} onSelectionChange={(key) => setActive(String(key))}>
              <SelectItem id="active">启用</SelectItem>
              <SelectItem id="inactive">停用</SelectItem>
            </Select>
            <Input label="重置密码" type="password" value={password} onChange={setPassword} placeholder="留空表示不修改，至少 8 位" hint={passwordHint} />
          </div>
        </ModalBody>
        <ModalFooter>
          <Button variant="secondary" onClick={() => setEditTarget(null)} disabled={busy}>取消</Button>
          <Button onClick={save} disabled={busy || Boolean(password) && password.length < 8}>{busy ? "保存中…" : "保存"}</Button>
        </ModalFooter>
      </Modal>
    </Surface>
  );
}
