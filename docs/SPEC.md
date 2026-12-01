# 隔音板夜间配送安装召回的请求和发布契约

## fit-install 请求字段

| 字段 | 类型 | 样例 |
|---|---|---|
| `estate` | 业务范围编码 | `orchard-court` |
| `subject` | 稳定业务主体编码 | `preview-operator` |
| `text` | 查询原文，最多 1000 字符 | `acoustic` |
| `at` | 含时区偏移的时间，仅值班回放使用 | `2030-06-05T14:00:00Z` |
| `request_id` | 当期幂等键，可选 | `desk-preview` |
| `limit` | 1 到 30 条 | `3` |

`facts` 接受下表字段，数字必须有限，时间统一转为 UTC。`!` 或 `-` 可在单独的检索词前表示排除。普通查询的业务时点由服务器确定。

| 业务字段 | 类型 | 示例 |
|---|---|---|
| `material` | `text` | `"felt"` |
| `panel_mm` | `number` | `1180` |
| `lift_clearance_mm` | `number` | `1450` |
| `start_at` | `time` | `"2030-06-05T14:20:00Z"` |
| `finish_at` | `time` | `"2030-06-05T15:45:00Z"` |
| `noise_authorized` | `flag` | `true` |
| `easting` | `number` | `4.0` |
| `northing` | `number` | `1.0` |
| `max_drive` | `number` | `6` |

## 状态与生效

`publication` 唯一标记一张变更单，`expected_cursor` 是发单时查询到的记录游标。`changes` 包含 `put` 和 `delete` 操作。`crew` 是主记录类型，属性明细可查看 `sample_data/crew-opening.json`。`alias` 指向主记录，`signal` 保存上游观测，`block` 保存独立运行禁用。一个变更单内同一记录只接受一次。非法普通录入按行隔离，破损停用命令使整张变更单回滚。

发布和代际切换串行提交。`generation` 表示被读到的目录，`cursor` 表示最近成功的目录写操作。切换旧代际时当前停用登记仍然生效。`valid_from` 包含起始时点，`valid_until` 到达即失效。读取方先锁定一个发布视图，再沿检索、资质判断、结果编排及回执写入传递版本。

## 结果

正常动作 `propose-acoustic-fit` 会返回 `installation_options` 及入选来源。无法自动裁决时返回 `refer-to-installation-desk`，`reasons` 按业务拒绝原因汇总。回执绑定主体、即时授权组和发布游标，重试相同幂等键可凭回执复现当期决策。`as_of` 为决策时点，`decision_window` 列明复核截止时点。授权变化、运行禁用生效或回执到期后，重新查询需要使用新的幂等键。

值班签收可调用 `POST /crew/receipts/{identity}/accept-fit?scope=orchard-court`，请求体为 `{"choice":"候选标识"}`。调用者须具备当期回执的主体和授权组。服务保存首次签收时间、回执版本及业务证据。

## 同晚排班（duty roster）

`POST /crew/duty-roster` 面向值班端，把同一晚多张待派单一次性编排为班组排班建议，需要值班凭据。请求顶层含 `roster_id`、`estate`、可选 `at`（值班回放时点）和 `jobs`（1 到 100 张单）。每张单含 `id`、`label`、`urgency`（`normal`/`urgent`）、`panel_kind`（`standard`/`special`）和与 fit-install 相同的 `facts`，`start_at`、`finish_at` 必填。

每张单仍独立走三路召回（`material-skills`、`job-history`、`travel-distance`）与禁噪、资质、进门证复核。班组目录可在 `attributes` 上声明三个可选标记：`veteran`（熟手）、`property_handover_ready`（可独立完成物业交接）、`special_panel`（特殊板材熟手）。

排班规则：

1. 工单按 `(special, urgent)`、`(standard, urgent)`、`(special, normal)`、`(standard, normal)` 的顺序入派，特殊板材急单先于普通单占用特殊板材熟手。
2. 普通单候选中若存在通用班组，特殊板材熟手退出该单候选，避免急单无人可接；没有通用班组时才回落到特殊板材熟手。
3. 班组排序在召回分上叠加熟手与物业交接权重，熟手优先、能独立完成物业交接者优先。
4. 施工时段按半开区间判重叠，重叠单不得派给同一班组；并发签收同样受此时段占用约束。边界相接（上一单 `finish_at` 等于下一单 `start_at`）不算冲突。
5. 某张单没有合格班组，或合格班组全部被重叠占用时，进入 `manual_review` 留待人工，其余单照常派出。

正常动作 `publish-duty-roster` 返回 `assignments`（含 `job_id`、`crew_id`、`reason`、`score`、`locked` 与施工证据）、`manual_review`、`overlap_holds` 和三路召回计数；一张可派单都没有时回退为 `refer-to-installation-desk`。

同一 `roster_id` 表示同一晚队列。新单入队后重新提交即重算：已通过 `POST /crew/duty-roster/{roster_id}/accept` 签收的派单保持原班组和时段（`locked: true`），其占用窗口继续约束其他单；改动已签收工单的输入会返回 `locked_job_input_changed` 冲突。读取当前排班用 `GET /crew/duty-roster/{roster_id}?scope=orchard-court`。签收请求体为 `{"job_id":"工单标识","choice":"班组标识"}`，可带 `at` 做值班回放，凭证窗口规则与单工单签收一致。
