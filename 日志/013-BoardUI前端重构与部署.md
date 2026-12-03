# 013 - BoardUI 前端重构与部署

## 上一步是什么

012 完成了 Docker 镜像构建和 CSPT2 容器内端到端验证，平台后端、25 个模型、对象存储和 Docker 运行时均已打通。但前端仍是旧版自定义深色界面，用户明确要求“完全推翻，重新设计，最好都用别人现成的模板、组件，不要自己设计”，并指定参考 BoardUI、Bencho、Watermelon UI。

## 这一步做了什么

### 1. 用 BoardUI 重建前端

- 新建 React 19 + Vite 8 + TypeScript 7 + Tailwind CSS 4 工程，接入 BoardUI 免费组件（源码位于 `frontend/components`，基于 React Aria Components）。
- 通过 BoardUI CLI 安装并组合使用：app-shell/sidebar、stat-cards、data-table、revenue/orders chart、file-upload、theme-toggle、select、modal、input、button、tabs、progress、skeleton、toast、chip、status-dot、counter、breadcrumb、search-field、divider、tooltip。
- 保留平台原有信息架构，重写全部页面：
  - 仪表盘、数据集、数据集详情、模型库、模型详情、模型资产、实验列表、新建实验、实验详情、实验组、对比中心、系统设置。
- 新增统一页面框架 `src/layout/AppFrame.tsx`：BoardUI 侧栏 + 面包屑 + 页面标题 + 主操作区 + 最大 1300px 居中内容列 + 移动端抽屉。
- 图表统一封装在 `src/components/charts.tsx`（训练曲线、逐类精度、对比热图、混淆矩阵），运行列表复用 `src/components/RunsTable.tsx`。
- 旧前端源码移动到本地 `var/archive/frontend-legacy/`（`var/` 已 gitignore），仓库内只保留新前端。

### 2. 中文界面与视觉层级修正

- 侧栏、面包屑、页面标题、状态 chip、表格表头全部中文化；移除模板自带的 Support/Help 项，保留“设置”。
- 补齐 `needs_gt`（缺少真值）、`ingesting`（入库中）等状态映射。
- 数据集卡片：形状/波段/划分/标注像素中文化。
- 新建实验：数据划分、种子、阶段等术语中文化；模型列表改为固定高度滚动，避免 25 个模型把页面拉得过长。
- 实验详情：训练曲线图例改为训练/验证/测试；Kappa 补 `%`；逐类精度显示全部类别并加大图高，避免标签重叠；分类图改为按最大高度自适应。
- 模型详情：能力标签由原始 `per_epoch_metrics: true` 改为“逐 epoch 指标 / 分类图 / 权重文件 / 推理”等可读 chip，并把 `spectra/torch` 翻译为“光谱向量 / PyTorch”。
- 仪表盘最近实验表在 compact 模式下精简列，避免横向截断。
- 列表页主按钮保留唯一 primary；模型卡片内 CTA 改为 secondary，降低视觉噪音。

### 3. 部署与验收

- `scripts/start.sh` 的自动构建判断从只看 `frontend/src` 扩展为检查 `src/pages/components/lib/styles/App.tsx`，源码更新会自动重建。
- 重新构建并重启 API，8010 直接提供新前端静态文件。
- 字体改为本地自托管：Inter 和 JetBrains Mono 的 woff2 下载到 `frontend/public/fonts/`，`fonts.css` 重写为 `/fonts/*.woff2`；后端新增 `/fonts` 与 `/favicon.svg` 静态挂载，避免离线或网络切换时字体请求失败。
- 新增 `frontend/scripts/ui-smoke.mjs`（Playwright 1.65.2 + Chromium headless）：
  - 8 个主路由 + 数据集详情 + 模型详情 + 运行详情 + 模型导入弹窗 + 对比结果 + 移动端抽屉；
  - 检查 console error、page error、failed request、横向溢出、中文残留英文关键词；
  - 截图输出到 `var/ui-smoke/`。
- 为验证有数据状态，临时创建 2 个 MLP 1-epoch 实验（Botswana，seed 42/7），检查运行详情、模型资产、对比结果和仪表盘；验收后已删除实验、模型资产和 split，平台恢复 14 数据集 / 25 模型 / 0 run / 0 asset。

## 为什么这么做

- 用户明确要求使用现成组件库，不再自研视觉。BoardUI 免费组件提供完整的 token、暗色模式、可访问性和一致的表单/表格样式，比继续修改旧界面更彻底。
- 旧前端保留在 `var/archive` 而不是删除到不可恢复，便于对照；但不进入仓库，避免两套前端长期并存。
- 中文化和技术术语统一，减少“模板感”和英文混杂；主次层级通过 primary/secondary 按钮、卡片层级和紧凑表格实现。
- 用真实 run 验证详情页和对比页，避免只验证空状态；验收数据随后清理，符合“smoke 结果用完就删”的约定。

## 效果与验证

- `npm run build` 通过：2445 modules，JS 约 1.41MB（gzip 415KB），CSS 约 217KB（gzip 32KB）。
- Playwright：17 个页面/弹窗/详情检查通过，全部路由 200；0 console error、0 page error、0 failed request；Inter 与 JetBrains Mono 均加载成功；1440/390 宽度均无横向溢出；移动端导航可打开。
- 中文残留检查：无 `Quick Search / Support / Settings / Model Zoo / Experiments / Overview / Compare` 等英文界面词。
- 真实数据验收：MLP run 详情正确显示 OA/AA/Kappa、训练曲线、逐类精度、混淆矩阵、分类图、权重文件；模型资产表显示 checkpoint 下载/重命名/删除入口；两个 run 的对比页正确显示指标表和曲线。
- pytest：10 passed。
- 平台状态：14 数据集、25 模型、0 run、0 model asset、0 split。

## 剩余边界

1. 数据集类别名、模型 family 和模型描述仍来自后端/适配器的英文元数据；这些是数据内容，不是界面文案。
2. 分类图为真实场景比例，Botswana 等窄长场景在卡片中仍呈窄条，这是数据形状而非样式问题。
3. 对比热图列较多时依赖横向滚动；后续可增加列宽自适应或类别折叠。
4. 旧前端仅保留在本地 `var/archive/frontend-legacy`，未纳入版本管理；如需回滚需从 git 历史恢复。
5. BenchUI/Watermelon UI 未单独引入，当前以 BoardUI 的免费组件和 token 为主，避免多套设计系统混用。

## 下一步要干什么

1. 提交并 push 本次前端重构、文档和环境快照更新。
2. 用 UI 正式创建一次有意义的实验，留下第一条正式 run 和模型资产（本轮验收数据已清理）。
3. 如需进一步统一，可把模型描述/数据集类别名做成可编辑的中文别名表。
4. 继续补充 BoardUI 组件在窄屏表格、长类别名和深色模式下的细节验收。
