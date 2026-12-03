# 028 - 日期筛选改用 BoardUI 组件

## 上一步是什么

027 把「我的账号」拆成独立 `/account` 页面。用户指出实验筛选里的日期输入仍是浏览器原生日期选择器，要求：

> 这个也要用组件啊；前端所有的部分都要用别人开发好的组件库的组件；但是要保证设计风格统一。

## 这一步做了什么

- 实验/对比筛选的「开始日期」「结束日期」从原生 `<input type="date">` 改为 BoardUI `DatePicker`（`components/base/date-picker`）。
- 日期选择器使用 BoardUI 的 Calendar、Popover、月份切换、日期单元格、取消/确定按钮和日期 chip，不再出现浏览器原生日期弹层。
- 扩展 BoardUI DatePicker 的可配置文案：
  - `placeholder`：选择日期
  - `cancelLabel`：取消
  - `applyLabel`：确定
  - `dateChipLabel`：日期
  - `displayLocale`：zh-CN
- 使用 `I18nProvider locale="zh-CN"` 包裹 DatePicker，使月份、星期标题和日期面板保持中文。
- 审计了页面和组件中的原生表单控件：没有剩余的 `<input>`、`<select>`、`<textarea>` 直接使用；筛选、表单、上传均走 BoardUI 组件。

## 为什么这么做

- 原生日期控件与 BoardUI 的视觉和交互不一致，尤其在深色/浅色主题、圆角、弹层样式上明显；
- 用户明确要求所有前端部分优先使用现成组件库组件；
- BoardUI DatePicker 已包含日历、月份切换、确认/取消和可编辑日期 chip，直接使用比自己实现更统一。

## 效果与验证

- 实验页点击「选择日期」打开 BoardUI 月份面板：
  - 月份显示「2026年12月」；
  - 星期标题为中文；
  - 底部按钮「取消 / 确定」；
  - 不再触发浏览器原生日期选择器。
- 选择日期后筛选参数仍按 ISO 日期传给后端，原有日期过滤逻辑不变。
- 前端构建通过；Playwright 无 console/page/request 错误；pytest：10 passed。
- 现有 `lzj` 管理员账号保留，测试临时账号已删除。

## 剩余边界

1. BoardUI DatePicker 目前只用于筛选日期；表单中如果需要日期字段，可复用同一组件。
2. 日期范围暂不支持区间选择器，仍是两个独立 DatePicker；后续可换 BoardUI DateRangePicker。
3. 日期筛选仍按 run 创建时间，和历史导入的原始结果时间一致。

## 下一步要干什么

1. 提交并 push BoardUI 日期筛选改动。
2. 如需区间选择，接入 BoardUI `DateRangePicker`。
3. 继续按 AGENTS 规则审计其余页面是否还有自绘控件。
