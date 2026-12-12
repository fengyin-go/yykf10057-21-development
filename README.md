# 数据校验规则引擎

接收各数据源提交的校验任务，按规则集分配可过期的校验租约，核对校验报告与异常记录。

运行 `make setup` 安装依赖，`make run` 启动服务。OpenAPI 规范位于 `/openapi.json`，交互式接口文档位于 `/docs`。运行 `make test` 检查服务契约。

```sh
curl http://127.0.0.1:8000/api/health
curl -X POST http://127.0.0.1:8000/api/dispatch/jobs -H 'Content-Type: application/json' -d '{"reference":"RADIO-017","message":"发送排期"}'
curl -X POST http://127.0.0.1:8000/api/dispatch/claim -H 'Content-Type: application/json' -d '{"worker":"node-01"}'
curl http://127.0.0.1:8000/api/dispatch/jobs
```

用领取响应中的 `id` 与 `token` 向 `POST /api/dispatch/jobs/{id}/ack` 发送完成回执。租约有效期为 60 秒。重复投递相同编号及内容会返回原记录，编号冲突或租约失效返回 HTTP 409。数据保存在 `backend/runtime/`。`POST /api/intake/{模块}` 按各模块的字段契约登记资料。

## 核对校验缺项（未验行办件回执）

空校验输入区分两类成因：**无样本**（批次下没有任何采样行，回执拒绝开立）与**素材尚未到齐**（采样行存在但部分行缺原件，回执照常开立并把缺件行登记为“待原件”）。无法调阅原件的采样不能按已校验通过入账。

- `POST /api/verification/receipts`：开立未验行办件回执，按行登记每份采样的原件证据。
- `POST /api/verification/receipts/{id}/lines/{行号}/supplement`：值班员补交后到原件，只登记本行，不取代其它行已确认的证据。
- `POST /api/verification/receipts/{id}/lines/{行号}/verify`：实际调阅原件核对该行；无原件不得核验通过。
- `POST /api/verification/receipts/{id}/stage-confirm`：主管凭原回执发起阶段确认。`范围=sample` 配合 `行号` 可单独确认一个已查样本；`范围=batch` 要求整批资料齐备，缺一即明确“待齐”。
- `POST /api/verification/receipts/{id}/review-submit`：凭回执向复查端实际提交阶段签收，返回 `已采纳` 或 `待齐`。
- `GET /api/verification/receipts/{id}/explanation`：辨认已核对与尚无依据的行，解释各行确认是否生效。
- `GET /api/verification/receipts/{id}/report-view` 与 `POST /api/pipeline/receipt-report`：报告按回执关联实际收到的证据，仅已核对确认的行计入“通过/已入账”，缺项行计入“缺项行数”且不入账。
