# HISplatform 前端

React 19 + Vite 8 + TypeScript 7 + Tailwind CSS 4，界面组件来自 BoardUI 免费组件（源码位于 `components/`，基于 React Aria Components）。

## 目录

```text
frontend/
├── components/     BoardUI 组件（源码自有，@/ 别名）
├── pages/          业务页面
├── lib/            REST/SSE 客户端与格式化
├── src/
│   ├── layout/     AppFrame（侧栏、面包屑、页面头）
│   ├── components/ 图表、运行表格、通用 UI
│   └── main.tsx    应用入口
├── styles/         BoardUI 设计 token
└── scripts/        Playwright UI 验收
```

## 命令

```bash
npm install
npm run dev        # Vite 开发服务器，端口 5174，/api 代理到 8010
npm run lint       # oxlint 静态检查
npm test           # vitest 单元测试
npm run build      # tsc -b + vite build，输出 dist/
npm run ui-smoke   # 需要 API 已在 8010 运行
```

完整启动方式见仓库根目录 `README.zh-CN.md`。
