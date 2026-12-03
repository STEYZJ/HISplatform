import { AppFrame } from "@/src/layout/AppFrame";
import { AccountSettings } from "@/src/components/AccountSettings";

export default function AccountPage() {
  return (
    <AppFrame title="我的账号" eyebrow="个人设置">
      <AccountSettings />
    </AppFrame>
  );
}
