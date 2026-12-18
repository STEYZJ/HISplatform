# HISplatform 前端

React 19 + Vite 8 + TypeScript 7 + Tailwind CSS 4，界面组件来自 BoardUI 免费组件（源码位于 `components/`，基于 React Aria Components）。

## 目录

```text
frontend/
├── components/     BoardUI 组件（源码自有，@/ 别名）
├── pages/          业务页面（按路由懒加载）
├── lib/            REST/SSE 客户端、格式化、错误上报（error-reporting.ts）
├── src/
│   ├── layout/     AppFrame（侧栏、面包屑、页面头）
│   ├── components/ 图表、运行表格、通用 UI、ErrorBoundary
│   └── main.tsx    应用入口
├── styles/         BoardUI 设计 token
└── scripts/        Playwright UI 验收
```

## 路由懒加载与构建拆分

- `App.tsx` 保留 `LoginPage` 与 `AuthContext` 等首屏必要模块同步加载；其余业务页面使用 `React.lazy(() => import("@/pages/..."))` 按路由动态加载，并由中文 `Suspense` fallback（“页面加载中…”）兜底。所有路由路径、权限守卫与页面默认导出保持不变。
- `vite.config.ts` 通过 Vite 8 / Rolldown 的 `build.rolldownOptions.output.codeSplitting.groups` 拆分共享依赖：`react-vendor`、`react-aria`、`recharts`、`icons`、`ai-sdk`、`motion` 等。
- 本地构建实测：入口 `index-*.js` 从原先约 1.76 MB 降至约 128 kB（gzip 约 48 kB）；主要依赖块约：`recharts` 469 kB、`react-aria` 396 kB、`react-vendor` 291 kB、`motion` 125 kB；不再出现 >500 kB chunk 警告。

## 错误边界与客户端错误上报

- `src/components/ErrorBoundary.tsx` 包裹 `src/main.tsx` 中的 `<App />`，渲染异常时展示中文全屏错误页，提供“刷新页面”和“返回首页”按钮；`componentDidCatch` 调用 `reportClientError(error, { componentStack })`。`Toaster` 位于错误边界外，仍可正常使用。
- `lib/error-reporting.ts` 负责客户端上报：
  - `reportClientError(error, context?)` 以 `POST /api/client-errors` 发送 JSON（`Content-Type: application/json`、`keepalive: true`），字段为 `message`、可选 `stack` / `component_stack` / `url` / `user_agent`；仅从错误对象和页面上下文提取字段，不读取或发送 cookie、token、密码、认证头；请求失败静默处理。
  - 截断限制：message ≤ 1000，stack / component_stack ≤ 6000，url / user_agent ≤ 500。
  - 去重与限流：相同 signature（message + url + stack 前 200 字符）在 10 秒内只上报一次；单页最多上报 20 次；忽略 `ResizeObserver loop ...` 噪声。
  - `installGlobalErrorReporting()` 监听 `window` 的 `error` 与 `unhandledrejection`，重复调用幂等并返回清理函数；无 `window`、无 `fetch` 或 `navigator.webdriver` 为真时安全跳过。应用在 `src/main.tsx` 启动时调用一次。
  - 为便于测试导出纯函数/可注入依赖：`buildErrorPayload`、`truncateText`、`reportErrorWith`、`resetClientErrorReporting`。
  - 后端接口：`POST /api/client-errors`，接收上述 JSON 并返回 JSON，未登录也允许。

## 命令

```bash
npm install
npm run dev        # Vite 开发服务器，端口 5174，/api 代理到 8010
npm run lint       # oxlint 静态检查（要求 0 errors / 0 warnings）
npm test           # vitest 单元测试（含 lib/error-reporting.test.ts）
npm run build      # tsc -b + vite build，输出 dist/ 并检查分包
npm run preview    # 预览生产构建
npm run ui-smoke   # 需要 API 已在 8010 运行
```

当前验证结果：`npm run lint` 0 warnings / 0 errors；`npm test` 原有 43 个用例 + 新增 `lib/error-reporting.test.ts` 15 个用例全部通过（共 58 个）；`npm run build` 通过且无大 chunk 警告。

完整启动方式见仓库根目录 `README.zh-CN.md`。
