# 商超散称称差稽核

门店散称巡查员用这套工作台处理散称差额稳健异常与复秤取证。进入工作台可调整本班复核额度，查看每张散称签的预测、命中规则和处置，导出单班可复算记录。

## 本地运行

```sh
docker compose up -d --build
```

访问 `http://127.0.0.1:18648`。样例是可复算的模拟班次，涵盖正常历史、较迟回执、最新冲突版、缺测单和临时分区。

```sh
docker compose exec -T app python -m weighttally.entry evaluate --capacity 8 --strategy focus
docker compose exec -T app python -m weighttally.entry evaluate --input sample_data/scale_slips_sample.json --revoke WT-1101
docker compose exec -T app pytest -q
docker compose down --remove-orphans
```

撤证样本不再参与拟合、训练或校准，引用过它的旧预测立即失效；工作台逐票核对分数、区间与签发依据是否同版，缺少同版校准区间的票转人工且不占工位。详见[字段和时间窗](docs/SPEC.md)。

[字段和时间窗](docs/SPEC.md) · [模块与回归表](docs/DEPTH.md) · [HTTP 与自备数据](docs/RUNBOOK.md)
