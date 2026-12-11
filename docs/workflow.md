# 业务操作路径

相机测光校准咨询触点 → 按成熟预约窗校准的维修入口安排

| 接续来源 | 操作 | 可核验结果 |
|---|---|---|
| 上游登记 | `shop` | `{"rank": 1, "score": 89}` |
| repair_shops | `camera` | `{"rank": 1, "score": 88}` |
| cameras | `calibration` | `{"rank": 1, "score": 98}` |
| calibrations | `touchpoint` | `{"rank": 1, "score": 94}` |
| touchpoints | `forecast` | `{"rank": 1, "score": 15}` |

先执行 `python3 -m app demo`。示例会在临时数据库内重放当前结果、传入脏输入、撤回源记录、重新读取下游结果。`fixtures/desk.json` 可作为真实输入格式示例。


## 录入事件

`record-consult-event` 接收 `event`、`trace`、`kind`、`at` 和 `touchpoint`。可在点击前收到预约上传，但只有预约事件时间晚于归因窗内的点击才能计入。`at` 必须含时区。

## 交班回电名单

`list-callbacks` 接收 `forecast`、`as_of` 与可选 `window_hours`（默认 24），返回 `roster`（每项含 `trace` 与负责班次 `shift`）和 `count`。入选条件：有曝光（看过说明）、在归因窗内点进咨询、距首次曝光已满一个窗口、窗内点击之后没有有效预约。班次取咨询号 BLAKE2b 摘要的奇偶：偶数归 `early`（早班），奇数归 `night`（晚班），每位客人只接一通电话，两班重复查询归属一致。

事件按入口 `ref` 跨全部版本读取。交班再发布触点（新值班署名、新版本）并让预估政策跟随新版本后，名单上的咨询号、人数与班次照旧；新版本之后写入的事件与历史事件同属一个入口。晚到的预约补登后在相同 `as_of` 重算即撤单；相同事件键重复补登返回 `duplicate`，不重复撤单。窗（24 小时）外才到达的预约不取消回电任务。
