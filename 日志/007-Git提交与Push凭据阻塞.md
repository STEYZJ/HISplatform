# 007 - Git 提交与 Push 凭据阻塞

## 上一步是什么

006 完成了最终验证并准备 Git 提交：7 个测试通过、25 个模型 ready、14 个数据集、0 个实验、前端构建通过、MinIO 正常。

## 这一步做了什么

1. 确认 `.env`、`var/`、`frontend/node_modules`、`frontend/dist`、`.zcode/` 均被 `.gitignore` 忽略。
2. 暂存并提交 123 个文件，提交号 `055d15a`：
   - `feat: HSI classification experiment platform core`
   - 包含 backend、frontend、adapters、scripts、tests、docs、README、environment.txt、日志。
3. 添加 remote：`https://github.com/STEYZJ/HISplatform.git`。
4. 尝试推送：
   ```bash
   GIT_TERMINAL_PROMPT=0 git push -u origin feat/platform-core
   ```
   返回：
   ```text
   fatal: could not read Username for 'https://github.com': terminal prompts disabled
   ```
   说明本机没有可用的 GitHub HTTPS 凭据，且 `gh auth status` 显示未登录。

## 为什么这么做

- AGENTS.md 要求代码用 Git 管理、按任务分支、定期 commit/push。
- 凭据不能写入仓库或聊天；推送需要用户在自己的终端完成 GitHub 登录或 SSH key 配置。

## 效果与验证

- 本地提交成功：`feat/platform-core` 分支，`055d15a`。
- 工作区干净（提交后无未提交改动）。
- 远程 push 未完成，唯一原因是本机 GitHub 认证缺失，不是代码/仓库错误。

## 下一步要干什么

用户在本机终端任选一种方式完成认证后，再执行：

```bash
cd /data2/lzj/HISplatform
gh auth login          # 或配置 SSH key 并把 remote 改为 git@github.com:STEYZJ/HISplatform.git
git push -u origin feat/platform-core
```

认证完成后可创建 PR 到 `main`，并在 GitHub About 中填写中英文项目描述（AGENTS.md 要求）。之后继续对其余外部模型做真实 smoke。
