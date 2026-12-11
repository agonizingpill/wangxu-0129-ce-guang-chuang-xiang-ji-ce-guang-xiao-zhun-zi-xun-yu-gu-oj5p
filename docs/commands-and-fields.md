# 请求字段和参照关系

- `shop` 读取 city, slots，关联 无外部记录。示例请求 `{"ref": "shop-17", "city": "云津", "slots": 8}`。
- `camera` 读取 shop_key, mount, age，关联 repair_shops。示例请求 `{"ref": "cam-7", "shop_key": "shop-17", "mount": "M42", "age": 12, "repair_shops": "shop-17"}`。
- `calibration` 读取 camera_key, meter, target，关联 cameras。示例请求 `{"ref": "cal-7", "camera_key": "cam-7", "meter": 98, "target": 100, "cameras": "cam-7"}`。
- `touchpoint` 读取 calibration_key, channel, enabled，关联 calibrations。示例请求 `{"ref": "touch-7", "calibration_key": "cal-7", "channel": "web", "enabled": true, "calibrations": "cal-7"}`。
- `forecast` 读取 touchpoint_key, observations, conversions，关联 touchpoints。示例请求 `{"ref": "forecast-7", "touchpoint_key": "touch-7", "observations": 120, "conversions": 18, "touchpoints": "touch-7"}`。
- `record-consult-event` 读取 event, trace, kind, at, touchpoint，按入口与版本落库。示例请求 `{"event": "click-a", "trace": "a", "kind": "click", "at": "2026-12-07T09:00:00+00:00", "touchpoint": "touch-7"}`。
- `list-callbacks` 读取 forecast, as_of, window_hours，跨入口全部版本返回待回电咨询号与负责班次。示例请求 `{"forecast": "forecast-7", "as_of": "2026-12-09T12:00:00+00:00", "window_hours": 24}`，结果字段 `count` 与 `roster: [{"trace": "a", "shift": "early"}]`。
