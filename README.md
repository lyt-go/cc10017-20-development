# 岩土工程勘察数据管理系统

岩土工程师、钻探技师和试验员共同管理勘察钻孔数据，记录岩土样品试验结果，核验地层分层后按勘察规范编制报告。

这是一个前后端分离的管理平台：前端 Vue 3 + Vite + TypeScript，后端 FastAPI（Python）。
两边各自独立启动，前端 dev server 已关掉自动打开页面，启动后按终端打印的地址手工打开。

## 目录结构

```text
.
├── frontend/                 Vue 3 + Vite + TypeScript 前端
│   ├── src/views/WorkbenchView.vue|tsx  全部模块共享工作台
│   ├── src/views/RetestHandoverView.vue 复验换班交接手续台账
│   ├── src/data/modules.ts              18个业务模块 + 2张手续台账配置
│   ├── src/api/              统一请求封装
│   └── vite.config.ts        dev server 配置（open: false）
├── backend/                  FastAPI（Python） 后端
│   ├── app/routers/resource.py  通用查询/导出/登记/动作接口
│   ├── app/services/<key>.py    每个模块独立领域逻辑
│   ├── app/services/base.py     共享服务骨架
│   ├── app/services/pickup_flow.py   代领签认/送检回执/开验核验规则
│   ├── app/workflow_store.py    代领签认与送检回执手续台账
│   └── app/store.py          内存数据仓库与示例数据
├── .gitignore
└── docker-compose.yml
```

## 启动

### 后端

```bash
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
./run.sh
```

健康检查：`curl http://127.0.0.1:8000/api/health`

### 前端

```bash
cd frontend
npm ci
npm run dev
```

前端默认监听 `http://127.0.0.1:5173/`，dev server 不会自动打开浏览器，
需要自己访问。`/api` 由 vite 代理到后端 `http://127.0.0.1:8000`。

## 业务模块

| 模块 | 目录 | 业务对象 | 主要字段 |
| --- | --- | --- | --- |
| 项目登记 | `project_register` | 勘察项目 | 项目编号、项目名称、工程地点 |
| 钻孔记录 | `borehole_record` | 钻孔档案 | 钻孔编号、所属项目、钻孔深度 |
| 地层划分 | `stratum_layer` | 地层记录 | 所属钻孔、层序编号、层底深度 |
| 土样采集 | `soil_sample` | 土样档案 | 样品编号、取样钻孔、取样深度 |
| 室内试验 | `lab_test` | 试验记录 | 试验编号、样品编号、试验项目 |
| 原位测试 | `in_situ_test` | 测试记录 | 测试编号、测试钻孔、测试类型 |
| 岩样鉴定 | `rock_sample` | 岩样档案 | 岩样编号、取样钻孔、岩石名称 |
| 水文观测 | `groundwater_obs` | 水文记录 | 钻孔编号、初见水位、稳定水位 |
| 钻探日志 | `drilling_log` | 钻探记录 | 钻孔编号、钻进回次、进尺深度 |
| 测绘布点 | `survey_point` | 测点档案 | 测点编号、所属项目、坐标X |
| 剖面图编绘 | `profile_section` | 剖面资料 | 剖面编号、所属项目、剖面起点 |
| 承载力分析 | `bearing_capacity` | 分析结果 | 分析对象、持力层深度、承载力特征值 |
| 物探测试 | `seismic_survey` | 物探数据 | 测线编号、测试方法、测线长度 |
| 参数统计 | `parameter_stat` | 统计成果 | 统计范围、参数名称、样本数量 |
| 勘察报告 | `survey_report` | 报告编制 | 报告编号、所属项目、报告章节 |
| 质量审查 | `quality_check` | 审查记录 | 审查对象、审查类型、审查标准 |
| 仪器标定 | `equipment_calib` | 标定记录 | 仪器名称、仪器编号、标定日期 |
| 数据归档 | `data_archive` | 归档档案 | 归档对象、归档类型、数据量 |

复验换班交接另有两张手续台账（不属于上述 18 个通用模块，见后文）：

| 模块 | 目录 | 业务对象 | 主要字段 |
| --- | --- | --- | --- |
| 复验代领签认 | `pickup_authorization` | 代领签认单 | 工程编号、样品编号、用途、指定受托人、授权范围 |
| 土样送检回执 | `sample_submission` | 送检回执 | 送检回执编号、签认单编号、实际送样经办人、核对结果 |

## 约定

- 全部模块共享前端工作台和一套资源路由。各模块的业务规则位于 `backend/app/services/`。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message, entry, verification }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。


## 复验留样换班交接

保管员临时改班时，复验留样不能凭口头交接领走。系统用一组限定工程、样品和
用途的代领签认单，把“谁有权领哪份留样”固定在单人身上：

```text
代领签认单（指定受托人接单）
  → 土样送检登记（回执关联签认单，记录实际送样经办人）
  → 室内试验「开始试验」（按回执核对本轮用样权限）
```

约束：

- 创建签认单、查看同工程记录都不会产生代领权限；只有签认单上的指定受托人
  本人接单后，领用才生效。
- 同一份留样（工程 + 样品）同一时刻只允许一笔生效领用，并发提交时只有一笔接单成功。
- 送检登记必须关联一张已接单的签认单，且实际送样经办人必须是实际受托人。
- 撤销只追加撤销时间与轨迹，接单时间、实际受托人保留；已被试验使用或已完成的
  签认单不可撤销，事后换班不能改写已办签认。
- 「开始试验」在响应 `verification` 里返回批准结果、实际送样经办人、实际受托人、
  授权范围和可采用班组；签认已撤销时提示需要重新办理送检。

示例场景（`sample_submission` / `pickup_authorization` 的种子数据）：

| 对象 | 单号 | 情况 |
| --- | --- | --- |
| 早班签认 | `DJ-20261128-001` | 赵技师已接单，后因临时改班被撤销 |
| 早班送检 | `SJ-20261128-001` | 撤销前发出，仍在途 |
| 晚班签认 | `DJ-20261128-002` | 孙技师接单，授权范围与早班相同 |
| 晚班送检 | `SJ-20261128-002` | 晚班凭新签认重新办理 |

用两个回执分别调用 `POST /api/lab_test/6/actions`
（`SY-FY-A1-01`，样品 `FY-A1-01`）：早班回执不批准，晚班回执批准。
