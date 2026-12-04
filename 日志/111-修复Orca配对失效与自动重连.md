# 111 · 修复 Orca 配对失效与自动重连

## 上一步是什么

110 号日志补全了文献库缺失元数据，属于数据修复，没有改代码。

之后用户再次打开「智能体」页，仍然看到 Orca 的报错：

> Orca refused this browser
> Unauthorized. This pairing link may have expired or already been used. Create a new pairing link in Orca and open it.

这不是 Orca 没启动，也不是代理没通：之前的日志已经确认 `/orca/web-index.html`、`/orca/ws` 都能访问，Orca 也会在 `orca-devices.json` 里记录新的浏览器设备。问题出在**配对 token 的生命周期和前端缓存**。

## 根因

### 1. 单次配对 token 被 React Query 缓存了 10 分钟

`frontend/pages/Agent.tsx` 里 `webQuery` 原来是：

```ts
staleTime: 10 * 60_000
```

配对 URL 里的 token 是**一次性的**。在安全上下文（HTTPS 或 localhost）里，Orca 会把它换成持久设备密钥；但在普通的 `http://服务器IP:8010` 下，浏览器不是 secure context，`crypto.subtle` 不可用，Orca 无法生成 Ed25519 设备密钥，只能继续用临时 ticket。这个 ticket 在服务端首次使用后只有约 10 分钟窗口。

用户离开智能体页再回来时，React Query 直接把 10 分钟前缓存的旧 URL 交给 iframe，Orca 自然返回 `Unauthorized. This pairing link may have expired or already been used.`

### 2. 自动重连把 `?fresh=` 拼进了配对码

原来的 `recover()`：

```ts
setOverrideUrl(`${next.url}${next.url.includes("?") ? "&" : "?"}fresh=${Date.now()}`);
```

`next.url` 的 token 在 `#pairing=` 片段里。追加 `?fresh=` 后，它变成了配对码的一部分，base64 解码失败，Orca 认为链接非法。于是第一次失败后，**所有自动重试都注定失败**，页面一直停在报错卡片上。

### 3. 重连会清空整个同源 localStorage / IndexedDB

iframe 和平台是同一个 origin。原来的代码调用：

```ts
frame.contentWindow.localStorage.clear();
frame.contentWindow.sessionStorage.clear();
indexedDB.deleteDatabase(...)
```

这会连平台自己的 UI 状态、Orca 的持久设备密钥一起清掉，导致每次重连都只能重新配对，进一步放大前两个问题。

## 这一步做了什么

### 前端 `frontend/pages/Agent.tsx`

- `orca-web` 查询改为**每次挂载都重新取 token**：
  - `staleTime: 0`
  - `gcTime: 0`
  - `refetchOnMount: "always"`
  - 离开页面后缓存立即释放，回来时必定生成新配对链接。
- `recover()` 不再拼接 `?fresh`，直接把后端返回的 `next.url` 交给 iframe；
- iframe 增加 `key={activeUrl}`，token 改变时强制重新加载；
- 自动重连只删除 Orca 自己的 `orca.web.runtimeEnvironment.v1`，**不再清空整个 origin 存储**，保留平台状态和可复用的设备密钥；
- 增加 `recoveringRef` 锁和 5 秒冷却，避免 2.5 秒轮询重复触发重连；
- 手动「刷新」使用 `recover(true)`，绕过冷却；
- 错误检测补充中文：
  - `Orca 拒绝了此浏览器`
  - `配对链接可能已过期`
  - `连接已重置`
- 首次加载/切换页面不再复用旧 token。

### 后端 `backend/hsi_platform/api/orca_proxy.py`

- 不再返回 `direct_url`。它和 `url` 携带同一个一次性 token，只是指向 `127.0.0.1:6768`；前端不需要，也不应该拿到这个可直接消费 token 的地址。

### 类型与测试

- `frontend/types.ts` 移除 `direct_url`；
- `tests/test_agent.py` 增加断言：`/api/agent/orca/web` 的响应里不能出现 `direct_url`。

## 为什么这么干

- 单次 token 不能进任何缓存层，哪怕是 10 分钟的前端缓存；
- 重连必须用**新的** token，而不是在旧 token 上做 URL cache-busting；
- Orca 的持久设备密钥是浏览器端资产，清空它只会让问题更糟；
- 平台与 Orca iframe 同源，清空 localStorage 会误伤平台自身，必须按 key 精确清理；
- 返回 `direct_url` 没有业务价值，只会增加 token 泄漏和误用面。

## 验证

### 后端

```text
52 passed in 16.99s
```

### 前端

```text
npm run build
✓ built in 1.80s
```

### 浏览器端到端（Playwright + 真实 Orca 1.4.269）

1. **正常加载**：Agent 页能加载 Orca Web，工作区、设置、终端入口正常显示。
2. **坏 token 自动恢复**：拦截 `/api/agent/orca/web`，第一次返回把 `deviceToken` 改成全 0 的非法配对码；页面在数秒内自动请求第二次、拿到真实 token，并成功加载 Orca。
3. **SPA 来回切换**：从智能体页切到论文库再切回，每次都重新请求 `/api/agent/orca/web`，三次挂载拿到三个新 token，iframe 不再复用旧 token。
4. **非安全上下文**：用 `http://10.105.10.9:8012` 访问（`window.isSecureContext === false`），Orca 仍能加载；此场景下 Orca 不能持久化设备密钥，但每次进入页面会重新配对，不再卡在过期 token 上。

## 效果怎么样

- 旧 token 被缓存导致「一进页面就 Unauthorized」的路径已消除；
- 自动重连从「必然失败」变成「拿新 token 后恢复」；
- 重连不再清空平台自己的 localStorage；
- 后端不再把 loopback 直连 token 返回给浏览器；
- 测试和构建均通过。

## 下一步要干什么

1. 后端改动需要重启 8010 的 API 进程才会生效；前端 `dist` 已经更新，浏览器需要硬刷新一次（Ctrl+Shift+R）以避开旧 `index.html` 缓存。
2. 如果用户是通过 `http://服务器IP:8010` 访问，浏览器不是安全上下文，Orca 只能用临时 ticket：页面每次进入会重新配对，长时间断线后靠自动重连恢复。要获得持久设备密钥，建议通过 `http://localhost:8010`（SSH/IDE 端口转发到本机 localhost）或 HTTPS 访问。
3. 后续可考虑在页面上检测 `window.isSecureContext === false` 并给出一次性的提示，但不再把它做成每次加载都出现的说明文字。
