# Báo cáo Day 24 · Track 3 · Trương Văn Hải · 2A202604018

Fork: https://github.com/haihai868/K5-L3B-Track3-Day24-TruongVanHai-2A202604018-MCP-A2A-AI-Gateway

## 0. Dự đoán (viết và commit TRƯỚC khi chạy thí nghiệm)

Commit dự đoán: e30c203

| Điều kiện | Dự đoán `retries` | Dự đoán `fallback_cases` | Vì sao |
|---|---|---|---|
| `fault=0` | 0 | 0 | Server không tiêm lỗi nên không có lời gọi nào bị 503 thì không có gì để retry hay fallback. |
| `fault=0.05` | khoảng 22 (15–30) | 0 | Workflow gọi khoảng 424 request logic. Mỗi lần gọi lỗi độc lập với xác suất p=0,05 nên số retry kỳ vọng là 424×(p+p²) ≈ 22. Một request chỉ hết 3 lần thử khi lỗi liên tiếp 3 lần (p³ ≈ 1,25e-4), kỳ vọng 424×1,25e-4 ≈ 0,05 request, tức gần như chắc chắn 0 fallback. |
| `fault=0.2` | khoảng 100 (80–125) | 0 (dù khoảng 3 request cạn retry) | Số retry kỳ vọng 424×(0,2+0,04) ≈ 102. Xác suất cạn 3 lần thử là p³ = 0,008, kỳ vọng khoảng 3 request thất bại hẳn. Tuy vậy `solve_case` dùng `try_call`, nên request thất bại làm case bị hạ cấp (`needs_investigation`) chứ không raise `GatewayError`; do đó dự đoán `fallback_cases` (đếm các case CLI phải ghi fallback) vẫn là 0, còn `failures` khoảng 3 trở lên. |

Sau khi chạy: dự đoán nào sai, sai vì cơ chế gì?

Dự đoán sát thực tế: `fault=0` đúng 0/0; `fault=0.05` ra 20 retry (dự đoán ~22) và 0 fallback; `fault=0.2` ra 107 retry (dự đoán ~100), 3 failure `transient` (dự đoán ~3) và `fallback_cases`=0 nhờ `try_call`.

## 1. Thí nghiệm độ bền

Số lấy từ `results/runs.csv` (cột `note`, `requests`, `server_calls`, `retries`, `failures`,
`fallback_cases`). Điều kiện: 100 case, mock-server local, `--fault-rate` bằng `F`, cùng một
`workflow.py` (`workflow_sha` = `62320c152eac`).

| `note` | `workflow_sha` | `requests` | `server_calls` | `retries` | `failures` | `fallback_cases` |
|---|---|---|---|---|---|---|
| `fault=0` | `62320c152eac` | 424 | 424 | 0 | 0 | 0 |
| `fault=0.05` | `62320c152eac` | 424 | 444 | 20 | 0 | 0 |
| `fault=0.2` | `62320c152eac` | 420 | 527 | 107 | 3 (`transient`) | 0 |

Giải thích bằng số (metric và điều kiện nêu trong từng ý):

- **Retry che được lỗi tới đâu.** Ở `fault=0.05`, 20 retry xử lý hết các lỗi 503: `failures`=0 trên 424 request (0 request cạn 3 lần thử). Ở `fault=0.2`, 107 retry cứu được phần lớn, nhưng 3 trên 420 request (0,7 %) vẫn cạn 3 lần thử và thành `failures`=3 (`transient`). Con số này khớp xác suất lý thuyết p³ = 0,008 (kỳ vọng khoảng 3,4 request). Vậy retry che hoàn toàn ở mức lỗi 5 %, và bắt đầu để lọt lỗi ở mức 20 %.
- **Vì sao `server_calls` lớn hơn `requests`.** Mỗi retry là một lần gọi tới server mà không tạo thêm request logic, nên `server_calls` − `requests` đúng bằng `retries`: 444 − 424 = 20 ở `fault=0.05`, và 527 − 420 = 107 ở `fault=0.2`. Ở `fault=0` thì bằng nhau (424 = 424). `requests` giảm xuống 420 ở `fault=0.2` vì case bị hạ cấp sớm không gọi tiếp các tool còn lại.
- **Case bị ảnh hưởng ở `fault=0.2`.** `fallback_cases`=0 ở cả ba điều kiện, vì `solve_case` dùng `try_call` nên lỗi cạn retry không raise `GatewayError`, mà agent tự hạ cấp. Ở lần chạy đó có 2 case bị hạ cấp thành `insufficient_evidence` / `needs_investigation` (confidence 0,35, hoàn 0 BRL): `L3A_MOCK_010` (không lấy được payment) và `L3A_MOCK_054` (không lấy được refund). Kết luận đúng của hai case này (hoàn tiền đơn hết hàng và hoàn lại refund lỗi) bị mất trong lần chạy thí nghiệm, nên chỉ lần chạy cuối không lỗi (`final`) mới được dùng để nộp. Lần cạn retry thứ ba không làm đổi kết luận của case nào mà tôi xác nhận được.

## 2. Naive so với resilient (`day24 simulate`)

Điều kiện: giả lập offline, không mạng, bảng do `day24 simulate` in ra.

| scenario | naive | naive calls | resilient | calls | retry | dedup | ghi chú |
|---|---|---|---|---|---|---|---|
| happy_path | OK | 4 | OK | 4 | 0 | 0 | |
| transient_timeout | CRASH | 2 | OK | 3 | 1 | 0 | naive: `TimeoutError` ở `get_payments` |
| server_503_twice | CRASH | 1 | OK | 4 | 2 | 0 | naive: `503 service unavailable` ở `get_order` |
| hung_call | OK | 2 | OK | 3 | 1 | 0 | |
| full_outage | CRASH | 2 | FALLBACK | 4 | 2 | 0 | transient → `insufficient_evidence` |
| not_found | CRASH | 1 | FALLBACK | 1 | 0 | 0 | not_found → `insufficient_evidence` |
| bad_response | CRASH | 2 | FALLBACK | 2 | 0 | 0 | invalid_response → `insufficient_evidence` |
| duplicate_calls | OK | 5 | OK | 2 | 0 | 3 | |
| llm_primary_down | CRASH | 1 | OK | 1 | 0 | 0 | failover sang `secondary` |
| llm_bad_json | CRASH | 1 | OK | 1 | 0 | 0 | failover sang `secondary` |
| llm_all_down | CRASH | 1 | OK (rule_fallback) | 1 | 0 | 0 | |

Một kịch bản naive crash hoặc gọi trùng, và cơ chế sửa nó:

- `server_503_twice`: naive crash ở lần gọi `get_order` đầu tiên (1 lần gọi) vì 503. Resilient dùng `RetryPolicy` (tối đa 3 lần, backoff mũ có jitter) trong `_call_with_retry`; `classify` nhận ra "503 / unavailable / try again" là `TRANSIENT` (từ `TRANSIENT_MARKERS`) nên thử lại, thành công ở lần thứ 3 với 4 lần gọi tổng cộng.
- `duplicate_calls`: naive gọi 5 lần cho cùng một yêu cầu, resilient chỉ gọi server 2 lần và `dedup`=3, nhờ `idempotency_key(case_id, tool, args)` cùng cache kết quả và gộp lời gọi đang chạy. Mỗi lời gọi thừa còn sinh thêm một `evidence_ref` mới trong audit, nên dedup giữ audit gọn.

## 3. Phân tích 3 case

### 3.1 Một case `insufficient_evidence`: `L3A_MOCK_007`

Lời khách: "I paid for order 17730abf... and never heard back. What happened?". Order-agent gọi `get_order` và nhận evidence `found=false` kèm cảnh báo "entity not found in source system" (`ev_MOCK_b_KM-PTvEuKtoq6ubVNx0_FhfXC_12U6`). Không có đơn thì mọi tool khác (payment, shipment, refund) đều không có gì để kiểm, nên coordinator dừng ở đây: `primary_issue`=`insufficient_evidence`, `needs_investigation`, confidence 0,35, hoàn 0 BRL, hành động `ESCALATE_TO_MANUAL_REVIEW`, và trích dẫn đúng ref vắng mặt đó. Đây không phải `unsupported_claim`, vì `unsupported_claim` cần evidence tồn tại và nói ngược lời khách; ở đây không có evidence nào để so. Trên 100 case có 9 case loại này, tất cả được giữ confidence thấp theo bất biến của verifier.

### 3.2 Một case có `data_conflicts`: `L3A_MOCK_021`

Lời khách: "arrived 22 days late. I want compensation." Order-agent, item-agent và shipment-agent lấy `get_order`, `get_order_items`, `get_shipment`. `order_delivered_customer_date` của đơn khác `delivered_at` của shipment, nên policy-agent gọi `get_policy(data_sources)`: tracking của shipment là nguồn đáng tin. Tôi ghi `data_conflicts` với `field=delivered_at`, `sources=[order, shipment]`, `selected_source=shipment`, `resolution_code=SHIPMENT_TRACKING_AUTHORITATIVE`, rồi dùng ngày của shipment để kết luận trễ theo ngày lịch. Thời điểm bàn giao cho hãng không muộn hơn `shipping_limit_date` muộn nhất, nên bên chịu trách nhiệm là hãng vận chuyển (`carrier_loggi`): `late_delivery_logistics`, hoàn tổng phí ship 14,10 BRL (`LATE_DELIVERY_FREIGHT`), confidence 0,9 (thấp hơn 0,95 của case không xung đột). Evidence trích dẫn: order, items, shipment, `get_policy(late_delivery)`, `get_policy(data_sources)` (5 ref). Trong 6 case có xung đột, cả hai nguồn đều cho kết quả "trễ", nên nguồn được chọn không đổi kết luận; tôi chưa kiểm được trường hợp hai nguồn cho kết luận ngược nhau.

### 3.3 Một case tôi không chắc: `L3A_MOCK_010`

Lời khách: "item out of stock and I was charged anyway." Đơn `unavailable`, `items: []`, một payment đã capture 1.528,99 BRL. Theo policy `refund` ("hoàn toàn bộ số đã capture") tôi hoàn 1.528,99 BRL, `entity_id` là order_id, `seller_ids` rỗng (không gọi `get_seller` với id đoán). Tôi không chắc ba điểm: (a) số tiền lớn gấp nhiều lần các đơn khác nên có thể có phần không thuộc đơn này, nhưng evidence không cho cách kiểm; (b) bên chịu trách nhiệm tôi đặt `platform`, nhưng có thể đáp án mong đợi là `seller` hoặc `unknown` vì không có item; (c) ở `fault=0.2`, chính case này bị hạ cấp vì `get_payments` cạn retry, nghĩa là kết luận của tôi cho nó phụ thuộc may rủi của hạ tầng. Nếu có thêm thời gian tôi sẽ thêm nhánh hạ cấp có chọn lọc: giữ `unavailable_order_paid` với confidence thấp khi đã có order `unavailable` nhưng thiếu payment, thay vì rơi hẳn về `insufficient_evidence`.

## 4. Giới hạn

Bài là **mô phỏng**. Với mỗi phần, một hệ quả cụ thể cho kết luận của tôi:

| Phần mô phỏng | Hệ quả cho kết luận |
|---|---|
| Dữ liệu theo cấu trúc Olist, có tình huống được tiêm thêm | 100 case chia gần đều (9 case mỗi loại, 11 loại), nên bộ luật của tôi khớp từng loại sạch như vậy; dữ liệu thật hiếm khi sạch thế, nên tỉ lệ 100 % nhận diện được không suy ra được cho hệ thống thật. Cách tôi hoàn toàn số đã capture cho đơn hết hàng chưa được thử với đơn có item. |
| Lời khiếu nại sinh từ mẫu câu | Chỉ có 18 mẫu câu, nên từ khoá `late/never received` đủ để phân biệt `unsupported_claim`. Câu khiếu nại tự nhiên, nhiều ngôn ngữ hay nhiều vấn đề trong một câu sẽ làm luật từ khoá hụt; kết quả 100 case này không đo được điều đó. |
| Gateway chạy local, lỗi tiêm ngẫu nhiên theo `--fault-rate` | Lỗi chỉ là 503 độc lập từng lời gọi, không có lỗi tương quan hay timeout kéo dài. Vì vậy công thức p³ dự đoán đúng (3 lỗi cạn retry ở p=0,2), nhưng mức che lỗi 100 % ở p=0,05 không nói gì về một outage thật kéo dài vài phút. Độ trễ cũng chỉ vài mili giây nên không thấy được tác động của backoff lên thời gian xử lý thật. |
| Chấm bằng scorer so với đáp án có sẵn | Điểm scorer đo độ khớp với đáp án mô phỏng, không đo hậu quả với khách thật. Tôi không có đáp án nên không biết các lựa chọn như `platform` hay `entity_id` có đúng không (xem 3.3); điểm tự đánh giá của tôi chỉ là sự nhất quán nội bộ (`day24 validate`), không phải độ chính xác. |

## 5. Ghi nhận hỗ trợ

- AI: Antigravity (coding agent, mô hình Claude) đã đọc tài liệu của lab, viết bản đầu của `workflow.py`, `ARCHITECTURE.md` và báo cáo này, và chạy các lệnh `day24`. Tôi đã đọc lại các kết quả; số liệu trong báo cáo lấy trực tiếp từ `results/runs.csv` và đầu ra `day24 simulate`.
- Tài liệu đã đọc: `README.md`, `RUBRIC.md`, `RULES.md`, `SUBMISSION.md`, `CHECKPOINTS.md`, `docs/GUIDE.md`, `docs/mock-server.md`, `docs/resilience.md`, các schema trong `contracts/`.
- Người đã trao đổi: không có.

## 6. Bonus (nếu làm)

Không làm bonus (MCP Apps, AG-UI) trong bài này.
