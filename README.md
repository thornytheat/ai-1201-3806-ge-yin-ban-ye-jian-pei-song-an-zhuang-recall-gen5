> 本地环境准备见 [RUNNING.md](RUNNING.md)。当前执行环境不提供 Docker，不要先尝试 `docker compose`。

# 隔音板夜间配送安装召回

声学建材履约调度员在系统中处理带小区载货电梯和禁噪窗口的声板安装单。按板材规格和邻区施工队召回。禁噪、箱体限长与进门证到期在融合后再次校验。系统给出经夜间禁装复核的送装组合建议。

## 启动

```sh
docker compose up -d --build
docker compose exec -T app quietinstall status
docker compose exec -T app quietinstall demo
docker compose exec -T app pytest -q
```

本机接口 [API 文档](http://localhost:18205/docs)。服务使用一个本地 SQLite 数据库，Docker 卷 `desk-state` 保存发布和业务回执。`demo` 使用临时库执行开库、提交、变更、复查和切换五步，打印 JSON。演示数据的业务时钟为 2030 年 6 月 5 日。

## 操作

```sh
docker compose exec -T app quietinstall fit-install --from sample_data/first-crew-request.json --groups crew-desk
docker compose exec -T app quietinstall history
docker compose exec -T app quietinstall publish --from sample_data/crew-change-notice.json
docker compose exec -T app quietinstall switch --generation 1 --cursor 2
```

`publish` 接受 `--from -` 读取标准输入。退出码 2 表示业务字段无法验证，3 表示游标或幂等标记冲突，4 表示输入文件或状态库不可用。JSON 回执的主列表为 `installation_options`。在已有数据的库中发布时，应先读取 `status` 并更新变更单里的 `expected_cursor`。

同晚多工单排班在开库和 `sample_data/crew-night-desk.json` 扩展发布之后使用，主列表为 `assignments`，无合格班组的单进入 `manual_review`：

```sh
quietinstall publish --from sample_data/crew-night-desk.json
quietinstall roster --from sample_data/night-roster-request.json --groups crew-desk
quietinstall accept-roster --roster orchard-night-2030-06-05 --scope orchard-court \
  --job job-standard-a --choice crew-003 --subject preview-operator --groups crew-desk \
  --at 2030-06-05T14:05:00Z
quietinstall roster-receipt --roster orchard-night-2030-06-05 --scope orchard-court \
  --subject preview-operator --groups crew-desk
```

同一 `roster_id` 重新提交即按新队列重算；已签收派单锁定班组和时段，新入队单不得占用其重叠窗口。

本地 Python 3.12 也可直接运行 `pip install -r requirements.txt`、`pip install --no-deps -e .`、`quietinstall seed` 和 `quietinstall demo`。默认数据库路径 `state/quietinstall.sqlite`，可用环境变量 `APP_DB` 或 CLI `--db` 指定。

## HTTP 入口

`POST /crew/fit-install` 接收查询。读取当期回执用 `GET /crew/receipts/{identity}?scope=orchard-court`。写操作 `POST /crew/publications` 和 `POST /crew/edition-switch` 需要值班凭据。同晚排班 `POST /crew/duty-roster`、`GET /crew/duty-roster/{roster_id}` 与 `POST /crew/duty-roster/{roster_id}/accept` 同样需要值班凭据。设置 `.env` 的 `APP_OPERATOR_TOKEN` 及授权组 `APP_OPERATOR_GROUPS` 后重建服务，传 `Authorization: Bearer <值班凭据>`。预览样例所需业务授权组为 `crew-desk`。

匿名查询使用 `public` 主体，只读取公开资料。`APP_READERS_JSON` 可配置令牌到 `subject` 和 `groups` 的映射。权限由服务端映射解析。值班端可固定 `at` 回放业务，普通查询由服务端取当前时间。本地 CLI 由持有数据库文件权限的操作者使用。
