# 087 - 安装 Impeccable 设计技能

## 上一步是什么

086 从系统设置页移除了 GPU 卡片。随后用户给出 https://impeccable.cn/ 并说“安装”。

## 这一步做了什么

- 确认 Impeccable 是给 AI 编码工具用的设计工作流技能包（23+ 个设计命令、设计词汇、slop 检测）。
- 该工具没有为 ZCode 单独提供 provider；确认有效 provider 包含通用的 `agents`。
- 由于本机直连 GitHub Releases 超时（npm 源正常），改用镜像下载技能包：
  - `universal.zip` 及签名 `universal.zip.sig.json`（skill-v4.13.2）；
  - 通过 `IMPECCABLE_BUNDLE_PATH` 让 CLI 使用本地包安装。
- 安装到用户级：`npx impeccable install --providers=agents --scope=global --yes --no-hooks`
  → `~/.agents/skills/impeccable`（ZCode 的 `~/.zcode/skills` 与它是同一目录，已能识别该技能）。
- CLI 安装时引擎二进制（engine v0.1.36）同样因 GitHub 超时未下载。npm 包 `@impeccable/cli-linux-x64`
  已带同版本二进制，校验后放入版本化缓存：
  - `~/.impeccable/bin/0.1.36/impeccable`；
  - sha256 与技能内 `engine-checksums.txt` 一致，并写入 `.verified` 戳。
- 验证：
  - `~/.agents/skills/impeccable/scripts/impeccable engine-probe` → `impeccable-engine 0.1.36`；
  - 版本输出 `4.13.2`。

## 为什么这么干

- 直连 GitHub Releases 在当前网络不可用，但镜像可访问；下载的是同一份发布产物，签名由 CLI 内置 keyring 校验。
- `agents` provider 写入 `~/.agents/skills`，这是 ZCode 与 Codex 等环境共享的用户级技能目录，装一次即可全局使用。
- 引擎二进制放进 `~/.impeccable/bin/<version>/`，启动器会按 manifest 校验后直接复用，避免首次运行再联网下载。
- 用 `--no-hooks`：ZCode 不读取 Claude/Cursor 的 hook 清单，装了也无效，反而多写配置。

## 效果与验证

- ZCode 已在技能列表中识别 `impeccable`（`~/.agents/skills/impeccable/SKILL.md`）。
- 引擎握手正常，命令可直接执行，不依赖 Node。
- 未修改 HISplatform 仓库代码；仅更新 `environment.txt` 记录该环境变更。

## 下一步要干什么

1. 在具体前端项目中使用 `/impeccable init` 建立设计上下文（会写 DESIGN.md 等，需单独确认）。
2. 若以后 `impeccable update` 因网络失败，可继续用镜像下载 bundle 并设置 `IMPECCABLE_BUNDLE_PATH`。
