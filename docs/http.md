# HTTP 字段

启动前设置 CATALOG_VIEWER_TOKEN、CATALOG_EDITOR_TOKEN、CATALOG_PUBLISHER_TOKEN 和 CATALOG_INSPECTION_TOKEN，四个值须各不相同且至少 24 字符。
通过 Authorization: Bearer … 传递凭据。服务监听回环地址时，可直接从同机调用。各角色可用 CATALOG_<ROLE>_ACTOR 绑定稳定业务账号；巡检账号默认名为 inspection，可用 CATALOG_INSPECTION_ACTOR 覆盖。

| 方法 | 路径 | 输入或作用 |
|---|---|---|
| GET | /healthz | 运行时版本、SQLite 日志模式和当前发布 |
| GET | /v1/profile | 项目场景、查询样例和操作名称 |
| POST | /v1/search | query 对象和可选 observe 布尔值，记录曝光后返回 impression_id |
| POST | /v1/feedback | impression_id、item_id、event |
| GET | /v1/deltas | after、ceiling、limit，游标页只含变更元数据 |
| GET | /v1/releases | 版本、策略摘要和草稿状态 |
| POST | /v1/preview | revision、可选 examples 数组 |
| POST | /v1/ingest | 一个或多个具备 id 和单调 sequence 的 events |
| POST | /v1/stage | policy 对象 |
| POST | /v1/publish | revision、expected_generation、可选校验字段 |
| POST | /v1/rollback | expected_generation、target_generation |
| POST | /v1/operate | command、payload、expected_generation |
| GET | /v1/audit | after |
| GET | /v1/measurements | generation |
| POST | /v1/inspections | minute、destination、guide（tactile/step-free）、available，登记一条巡检答复 |
| GET | /v1/inspections | 可选 generation；查齐时段数、全空百分比、待查（当版最新或指定旧版） |
| POST | /v1/handovers | deadline、可选 generation；签发不可变交班单，建议带 Idempotency-Key |
| GET | /v1/handovers | handover_id；按单号取回签发时的原单 |

巡检只统计 inspection 账号留下的观察，同一分钟同一线路重试不重复增加时段数。交班单在签发时固化三栏数字与待查清单，之后到达的答复只进入当版最新记录（GET /v1/inspections），不回写旧单；带 generation 回看旧版仍能查到当时缺的导引要求。

变更请求需指定 Idempotency-Key。同账号使用相同键重放内容会读回原结果。换内容须换键。
输入错误、未授权、版本冲突分别返回 400、401/403、409。错误响应带 error 和 message。
