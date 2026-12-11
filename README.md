# 点径站·触觉步行换乘导引

展馆交通口按无台阶与触觉标线要求推荐换乘路径，用核验回执校准到达率。

## 本地运行

运行环境为 Python 3.11.2。只使用标准库，SQLite 以 WAL 模式保存状态。

```sh
python3 -m app seed
python3 -m app demo
python3 -m app deltas --limit 4
python3 -m app --actor demo-viewer --role viewer search examples/query.json
python3 -m app --actor demo-viewer --role viewer search examples/dirty-query.json
python3 -m app operate examples/operation.json --key sample-operation
python3 -m unittest
```

正常样例首条结果为 `TG-COVER`。异常样例结果为空或需澄清。

## 业务流程

- 按入口出口和导引需求查找路线
- 记录已核验的抵达回执与失败回执
- 校准下一版路线得分
- 临停路线立即停止推荐
- 按分钟登记河门触觉线与无台阶线巡检查询，签发不可变交班单

## 巡检交班

巡检账号（`--role inspection`，默认账号名 `inspection`）按分钟登记同一目的地两条导引线路的答复。
同一分钟同一线路的重试只保留首次答复，不重复增加时段数；只有巡检账号的带观察记录的查询计入指标。

```sh
python3 -m app --role inspection --actor inspection inspect examples/inspection.json
python3 -m app --role inspection --actor inspection inspections
python3 -m app --role inspection --actor inspection handover examples/handover.json --key shift-0900
python3 -m app --role inspection --actor inspection handover-receipt HO-…
```

- 当版最新记录与交班单都含“查齐时段数”“全空百分比”“待查”（逐个列出分钟、目的地和还欠的线路）。
- 交班单在签发时固化数字，之后到达的答复只进入当版最新记录，不回写原单；带 `--generation` 可回看旧版当时还缺的导引要求。
- 两班同一时刻用相同 `--key`（HTTP 为 `Idempotency-Key`）一起交班，只领到一张单。

## HTTP 服务

设置三个不同的 CATALOG_*_TOKEN 后运行 `python3 -m app serve --seed`。使用 Docker 时，也可运行 `docker compose up --build`。默认绑定同机的 8000 端口。

可用接口见 [HTTP 字段](docs/http.md)，上线与回滚规则见 [变更发布](docs/releases.md)。
