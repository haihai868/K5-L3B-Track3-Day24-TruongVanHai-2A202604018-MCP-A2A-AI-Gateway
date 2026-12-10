# Báo cáo Day 24 · Track 3 · Trương Văn Hải · 2A202604018

Fork: https://github.com/haihai868/K5-L3B-Track3-Day24-TruongVanHai-2A202604018-MCP-A2A-AI-Gateway

## 0. Dự đoán (viết và commit TRƯỚC khi chạy thí nghiệm)

Commit dự đoán: <điền mã commit>

| Điều kiện | Dự đoán `retries` | Dự đoán `fallback_cases` | Vì sao |
|---|---|---|---|
| `fault=0` | 0 | 0 | Server không tiêm lỗi nên không có lời gọi nào bị 503 thì không có gì để retry hay fallback. |
| `fault=0.05` | khoảng 22 (15–30) | 0 | Workflow gọi khoảng 424 request logic. Mỗi lần gọi lỗi độc lập với xác suất p=0,05 nên số retry kỳ vọng là 424×(p+p²) ≈ 22. Một request chỉ hết 3 lần thử khi lỗi liên tiếp 3 lần (p³ ≈ 1,25e-4), kỳ vọng 424×1,25e-4 ≈ 0,05 request, tức gần như chắc chắn 0 fallback. |
| `fault=0.2` | khoảng 100 (80–125) | 0 (dù khoảng 3 request cạn retry) | Số retry kỳ vọng 424×(0,2+0,04) ≈ 102. Xác suất cạn 3 lần thử là p³ = 0,008, kỳ vọng khoảng 3 request thất bại hẳn. Tuy vậy `solve_case` dùng `try_call`, nên request thất bại làm case bị hạ cấp (`needs_investigation`) chứ không raise `GatewayError`; do đó dự đoán `fallback_cases` (đếm các case CLI phải ghi fallback) vẫn là 0, còn `failures` khoảng 3 trở lên. |

Sau khi chạy: dự đoán nào sai, sai vì cơ chế gì?

<điền đối chiếu>

## 1. Thí nghiệm độ bền

Số lấy từ `results/runs.csv` (cột `note`, `requests`, `server_calls`, `retries`, `failures`,
`fallback_cases`).

| `note` | `workflow_sha` | `requests` | `server_calls` | `retries` | `failures` | `fallback_cases` |
|---|---|---|---|---|---|---|
| `fault=0` | 0 | 0 | Server không tiêm lỗi nên không có lời gọi nào bị 503 thì không có gì để retry hay fallback. | <điền> | <điền> | <điền> |
| `fault=0.05` | khoảng 22 (15–30) | 0 | Workflow gọi khoảng 424 request logic. Mỗi lần gọi lỗi độc lập với xác suất p=0,05 nên số retry kỳ vọng là 424×(p+p²) ≈ 22. Một request chỉ hết 3 lần thử khi lỗi liên tiếp 3 lần (p³ ≈ 1,25e-4), kỳ vọng 424×1,25e-4 ≈ 0,05 request, tức gần như chắc chắn 0 fallback. | <điền> | <điền> | <điền> |
| `fault=0.2` | khoảng 100 (80–125) | 0 (dù khoảng 3 request cạn retry) | Số retry kỳ vọng 424×(0,2+0,04) ≈ 102. Xác suất cạn 3 lần thử là p³ = 0,008, kỳ vọng khoảng 3 request thất bại hẳn. Tuy vậy `solve_case` dùng `try_call`, nên request thất bại làm case bị hạ cấp (`needs_investigation`) chứ không raise `GatewayError`; do đó dự đoán `fallback_cases` (đếm các case CLI phải ghi fallback) vẫn là 0, còn `failures` khoảng 3 trở lên. | <điền> | <điền> | <điền> |

Giải thích bằng số (nêu metric và điều kiện cho mọi so sánh):

- Retry che được lỗi tới mức `fault` nào? <điền>
- Vì sao `server_calls` lớn hơn `requests` khi có lỗi, và lớn hơn bao nhiêu? <điền>
- Case nào bị fallback ở `fault=0.2`, và điều đó ảnh hưởng gì tới kết luận của case? <điền>

## 2. Naive so với resilient (`day24 simulate`)

<điền bảng kết quả `day24 simulate`>

Một kịch bản naive crash hoặc gọi trùng, và cơ chế nào trong `resilience.py` sửa nó: <điền>

## 3. Phân tích 3 case

Mỗi case: lời khách nói gì, agent nào gọi tool nào, `evidence_ref` nào, kết luận và confidence.

### 3.1 Một case `insufficient_evidence`

<điền case_id và phân tích>

### 3.2 Một case có `data_conflicts`

<điền case_id và phân tích>

### 3.3 Một case bạn làm sai hoặc không chắc

<điền case_id, vì sao sai hoặc không chắc, sẽ sửa thế nào>

## 4. Giới hạn

Bài là **mô phỏng**. Với mỗi phần, nêu một hệ quả cụ thể cho kết luận của bạn:

| Phần mô phỏng | Hệ quả cho kết luận |
|---|---|
| Dữ liệu theo cấu trúc Olist, có tình huống được tiêm thêm | <điền> |
| Lời khiếu nại sinh từ mẫu câu | <điền> |
| Gateway chạy local, lỗi tiêm ngẫu nhiên theo `--fault-rate` | <điền> |
| Chấm bằng scorer so với đáp án có sẵn | <điền> |

## 5. Ghi nhận hỗ trợ

AI đã dùng (công cụ, cho phần nào), tài liệu đã đọc, người đã trao đổi:

<điền>

## 6. Bonus (nếu làm)

<điền: bài nào, thư mục `advanced/...`, cách chạy, ảnh chụp hoặc GIF, test>
