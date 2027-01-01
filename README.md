# 每日固定收益市场报告

每日自动生成的中国固定收益（债券）市场报告与「当下数据推演（CAP）」预测模型，覆盖货币政策与资金面、SHIBOR、国债收益率曲线、政金债/金融债发行、重要新闻、同业存单一二级价格、美元与美联储动态、早盘预测与一周情景推演，以及模型误差复盘。

> 所有结论仅供参考，非投资建议。

## 报告入口

<!-- REPORT:START -->
**国内直连（推荐，2027-01-01）**：[市场报告](https://ae4e79de5478512b3.app.workbuddy.host/?sharecode=D22UWBLN5C) · [CAP 推演模型](https://ae4e79de5478512b3.app.workbuddy.host/model_report_cap.html?sharecode=D22UWBLN5C)

**最新一期（2027-01-01）**：[市场报告](https://juan10281028.github.io/fixed-income-daily/) · [CAP 推演模型](https://juan10281028.github.io/fixed-income-daily/model_report_cap.html)

| 日期 | 主报告 | CAP 推演模型 |
|---|---|---|
| 2027-01-01 | [市场报告](https://juan10281028.github.io/fixed-income-daily/) | [CAP 推演模型](https://juan10281028.github.io/fixed-income-daily/model_report_cap.html) |
| 2026-12-31 | [市场报告](https://ae4e79de5478512b3.app.workbuddy.host/?sharecode=D22UWBLN5C) | [CAP 推演模型](https://ae4e79de5478512b3.app.workbuddy.host/model_report_cap.html?sharecode=D22UWBLN5C) |
| 2026-12-30 | [市场报告](https://ae4e79de5478512b3.app.workbuddy.host/?sharecode=D22UWBLN5C) | [CAP 推演模型](https://ae4e79de5478512b3.app.workbuddy.host/model_report_cap.html?sharecode=D22UWBLN5C) |
| 2026-12-29 | [市场报告](https://ae4e79de5478512b3.app.workbuddy.host/?sharecode=D22UWBLN5C) | [CAP 推演模型](https://ae4e79de5478512b3.app.workbuddy.host/model_report_cap.html?sharecode=D22UWBLN5C) |
| 2026-12-28 | [市场报告](https://ae4e79de5478512b3.app.workbuddy.host/?sharecode=D22UWBLN5C) | [CAP 推演模型](https://ae4e79de5478512b3.app.workbuddy.host/model_report_cap.html?sharecode=D22UWBLN5C) |
| 2026-12-25 | [市场报告](https://ae4e79de5478512b3.app.workbuddy.host/?sharecode=D22UWBLN5C) | [CAP 推演模型](https://ae4e79de5478512b3.app.workbuddy.host/model_report_cap.html?sharecode=D22UWBLN5C) |
| 2026-12-24 | [市场报告](https://ae4e79de5478512b3.app.workbuddy.host/?sharecode=D22UWBLN5C) | [CAP 推演模型](https://ae4e79de5478512b3.app.workbuddy.host/model_report_cap.html?sharecode=D22UWBLN5C) |
<!-- REPORT:END -->

## 目录结构

- `site/`：最新一期站点源文件（`index.html`、`model_report_cap.html`、`links.json`）
- `docs/`：GitHub Pages 发布目录（根为最新一期，`archive/<日期>/` 为历史归档）
- `scripts/`：日报管线（数据刷新、CAP 模型、报告生成、GitHub 同步）
- `data/`：市场快照、时序数据与模型校准日志
