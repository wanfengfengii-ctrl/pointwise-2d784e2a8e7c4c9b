# 显微镜在途换倍率

倍率用同一切片的两个已登记版号表示，两版使用相同的格界与坐标。冻结清单仍固定开场版。细看版由换镜申请指定。正在移动是指至少一笔实际起步的移镜还欠走格。换镜点包括申请时的镜心，细看版至少要用于这批移镜中的一个实际走格。每轴继续向原目标逐格移动。换镜当天所用版次以现场实显为准。

## HTTP 约定

| 请求 | 字段 | 返回 |
| --- | --- | --- |
| `POST /lens-change` | `session`, `request_id`, `version` | 受理或同参复领返回 200 和当前换镜单 |
| `GET /lens-change` | 查询参数 `session`, `request_id` | 返回当前换镜单。查询不推进镜心或换镜 |
| `POST /lens-confirm` | `session`, `request_id` | 确认口径使用此入口。实显或复领返回 200，已有受理单但此刻尚不可换时返回 202 和当前换镜单 |

换镜单包含 `session`、`request_id`、`from_version`、`to_version`、`policy`、`status`、`can_switch` 和 `receipt`。`policy` 为 `auto` 或 `confirm`，全服务公布一种。`status` 为 `waiting` 或 `switched`。`can_switch` 表示尚未换镜且此刻换镜仍能兑现原移镜。`receipt` 在待办时为 `null`，实显后固定 `session`、`request_id`、`from_version`、`to_version`、`center` 和 `after_sequence`。`after_sequence` 是换镜前最后一笔实走的序号，尚未走格时为 0。若跨到某格后立即自动换镜，到达该格的步仍属换镜前的实显。

新申请遇到不符合的场次、相同版号、不同格界或无可行走法时返回 409。目标版号按本场切片查找。未知场次、目标版或查询单号返回 404。已受理单的原号同参可在换镜前后查回，换镜后的原执保持原样。换镜造成的步进等待返回 202，响应含 `status: "waiting"`。受理期间尚未实际起步的移镜沿 `/moves` 的 `waiting` 结果处理，已实起原执仍能领取。`GET /view` 的 `version` 是当前实显版。

换镜场仍沿 `/close` 和 `/records` 签存及领取原格式领册。此类领册另含 `lens_change`，值为换镜原执，`walk` 内每笔实走另含 `version`。换镜当时的镜心只在实际走到过该格时纳入原走格与覆盖。普通场与既有领册沿用原结构。

## 同一场的两种办理结果

`samples/lens.json` 中的 `slides` 逐笔送 `/slides`，`lesson` 送 `/lessons`，所得 `manifest` 原样送 `/load`。将 `moves` 逐笔送 `/moves`。两笔首执都返回 `started` 后，用 `{"session":"lens-example","request_id":"L","version":"detail"}` 申请换镜。

采用自动口径时，镜心 [0,0] 已可换镜。先走纵轴返回 202，随后横、纵、横可走完。换镜原执的 `after_sequence` 是 0，三笔走格都用 `detail`。采用确认口径时，可先纵移到 [0,1]，此时确认返回 202。横移到 [1,1] 后以 `{"session":"lens-example","request_id":"L"}` 确认，再横移到 [2,1]。换镜原执的 `after_sequence` 是 2，三笔分别用 `wide`、`wide`、`detail`。两种口径都保留 X、Y 的原首执，闭场册都只有实际走过的三步。

现有服务的普通场对照可运行 `python3 -B check_lens_baseline.py`。该对照登记同样的两个版，按 `wide` 装台并依次纵、横、横实走，输出普通领册。API 运行清单启动就绪后，`GET /health` 返回 `{"status":"ready"}`。
