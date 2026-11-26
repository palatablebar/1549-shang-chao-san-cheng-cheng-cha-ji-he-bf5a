# WEIGH RECEIPT运行手册

更换班次或复算派单时使用。先确认 `/health` 返回 `ok`，再检查以下入口和凭证中的 `run_id`。

| 文档或路由 | 用途 |
|---|---|
| `sample_data/scale_slips_sample.json` | 同时提供拟合、校准、回放和当班的样例 |
| `GET /api/weighttally/overview` | 默认额度和样例处置 |
| `POST /api/weighttally/run` | 用 `capacity` 和 `strategy` 调整派单，也可同时提供 `records`、`as_of` 与 `revocations` |
| `GET /api/weighttally/stages/<环节>` | 样例的分环节核对，可传相同额度、策略 |

导入 JSON 对象时 `records` 为 1–2500 条单据，`as_of` 为整数工日；默认第 96 日。额度接受 1–60，策略接受 `balanced` 或 `focus`。入站异常保留于第一环节。整批缺少成熟窗口时响应 422 并给出原因。

`revocations` 为撤证清单，每项是单号或 `{key, revision}`。撤证样本不参与拟合、训练或校准；引用过它的旧预测立即失效。清单只随 `records` 一同提交。响应中的 `signing_version`、`sign_ledger`、`affected_by_revocation` 给出逐票分数、区间与签发依据是否同版。撤证后重算失败时，可从旧 `sign_ledger` 用 `weighttally.pipeline.recover` 恢复未被触动的票。

```sh
docker compose exec -T app python -m weighttally.entry evaluate --input sample_data/scale_slips_sample.json --capacity 9
```

在网页筛选单号、作业区或原因，点击结果中的单号查看完整字段与处置证据。下载 JSON 可检视结果、对照原始资料摘要和模型特征版本。
