# Architecture Record · Day 24 · Track 3

Tài liệu mô tả đúng những gì `src/student_agent/workflow.py` đang làm. Không ghi prompt hay suy luận riêng; hệ thống chỉ dùng luật xác định (không dùng LLM).

## 1. System overview

```text
inputs/<case_id>.json
   │
   ▼
Coordinator (solve_case) ──task_assigned──► Specialist agents ──handoff──► Coordinator
   │                                            │ gateway.try_call()
   │                                            ▼
   │                          ResilientGateway (idempotency · retry · timeout)
   │                                            │ MCP / HTTP + Bearer MCP_API_KEY
   │                                            ▼
   │                          MCP Evidence Gateway (9 tool get_*, audit.jsonl)
   ▼
Verifier (verify) ──verification_completed──► outputs/<case_id>.json + traces/trace.jsonl
```

Luồng một case:

1. Coordinator đọc `referenced_order_ids` và giao việc cho order-agent (`get_order`).
2. Nếu đơn không tồn tại (`found=false`) thì kết luận `insufficient_evidence` và trích dẫn chính evidence vắng mặt đó.
3. Đơn `canceled` hoặc `unavailable` đi nhánh hoàn tiền: refund-agent trước, sau đó payment-agent, item-agent, policy-agent.
4. Đơn đã giao đi nhánh thanh toán, giao hàng: payment-agent, item-agent, shipment-agent, rồi policy-agent theo loại vấn đề.
5. Verifier kiểm bản nháp, hạ cấp nếu vi phạm, ghi `verification_completed`, rồi mới trả output.

Lời khách chỉ dùng làm gợi ý (từ khoá về giao trễ để quyết định `unsupported_claim`); số tiền, ngày giờ, bên chịu trách nhiệm luôn lấy từ evidence và `get_policy`.

## 2. Agent ownership

| Actor | Input | Trách nhiệm | Output/handoff |
| --- | --- | --- | --- |
| Coordinator | `case`, `gateway`, `trace` | Chọn nhánh theo `order_status`, giao việc (`task_assigned`), ghép kết quả thành output theo schema | Bản nháp output cho verifier |
| Order | `order_id` | Chỉ gọi `get_order`; xác định tồn tại và trạng thái | `ORDER_FOUND` / `ORDER_NOT_FOUND` / `ORDER_UNAVAILABLE` |
| Item | `order_id` | Chỉ gọi `get_order_items`; tiền hàng, phí ship, seller, `shipping_limit_date` | `ITEMS_READY` |
| Payment | `order_id`, tiền hàng + ship | Chỉ gọi `get_payments`; phân biệt `duplicate_charge`, `payment_mismatch`, `valid_split_payment` | `PAYMENTS_READY` |
| Shipment | `order_id` | Chỉ gọi `get_shipment`; ngày giao theo ngày lịch, thời điểm bàn giao so với giờ giới hạn của seller | `SHIPMENT_READY` |
| Refund | `order_id` | Chỉ gọi `get_refunds`; phân biệt `pending` (trong SLA) và `failed` | `REFUNDS_READY` |
| Policy | `topic` | Chỉ gọi `get_policy` cho đúng chủ đề (`refund`, `late_delivery`, `refund_sla`, `payments`, `data_sources`); ghi `policy_decided` | `POLICY_READY` |
| Verifier | bản nháp output, tập ref đã nhận | Không gọi tool; chỉ kiểm bất biến và hạ cấp | `verification_completed` (`PASS` hoặc `DOWNGRADED_...`) |

Mỗi agent chỉ gọi tool của miền mình (quy ước trong code: hàm `*_agent` gọi đúng một tool). Không agent nào gọi `get_seller`, `get_customer`, `get_product` vì không cần, nên không phát sinh evidence thừa.

## 3. Giao tiếp giữa các agent

- Message envelope là các sự kiện trace: `task_assigned` (coordinator → agent, `decision_code` nêu việc), `tool_result_consumed` (agent, `tool_name`, `evidence_refs`), `handoff` (agent → coordinator, `decision_code` nêu kết quả).
- Correlation: mọi sự kiện mang `case_id`; idempotency key của gateway cũng chứa `case_id`, nên evidence không bị dùng chéo case.
- Điều kiện handoff: agent trả quyền về coordinator ngay sau khi lấy xong evidence của mình, dù thành công (`*_READY`) hay không (`*_UNAVAILABLE`). Coordinator mới là nơi duy nhất quyết định `primary_issue`.
- Timeout: do `ResilientGateway` (`call_timeout` 60 giây mỗi lần gọi, tối đa 3 lần thử).
- Tránh vòng lặp: luồng là cây quyết định một chiều (order → nhánh → agent), mỗi agent được gọi tối đa một lần cho mỗi case; không có agent gọi agent khác.

## 4. Evidence lifecycle

1. `EvidenceGateway.call` kiểm mỗi response theo `mcp-evidence-response-v1`; response sai hợp đồng thì thành `GatewayError(invalid_response)` và không được dùng.
2. `Ctx.fetch` lưu evidence vào `Ctx.evidence` và đưa `evidence_ref` vào `Ctx.all_refs`; ngay sau đó emit `tool_result_consumed` cho agent đã dùng.
3. Output chỉ trích dẫn các ref phục vụ kết luận, theo miền evidence mà đề liệt kê cho loại vấn đề (ví dụ `duplicate_charge` chỉ cần payment, item và policy). Evidence không liên quan thì không trích dù đã gọi.
4. Verifier kiểm mọi ref trong output đều nằm trong `Ctx.all_refs` của chính case này.
5. `Ctx` được tạo mới cho mỗi case và `forget_case` xoá cache gateway nên evidence không bị tái sử dụng giữa các case.

## 5. Failure policy

| Failure | Retry? | Fallback | Trace event/code |
| --- | --- | --- | --- |
| MCP timeout / 5xx / 429 | Có: tối đa 3 lần, exponential backoff + jitter, `call_timeout` 60s (`resilience.py`) | Hết lần retry, `try_call` trả `ToolOutcome(ok=False)`; agent hạ cấp case thành `insufficient_evidence` / `needs_investigation` (confidence 0,35, không hoàn tiền) và vẫn giữ các ref đã nhận | `verification_completed`, `PASS` (bản nháp đã là bản hạ cấp hợp lệ) |
| Not found | Không: cache âm theo idempotency key | Order `found=false` là bằng chứng vắng mặt: `insufficient_evidence`, trích dẫn chính ref đó | `handoff` `ORDER_NOT_FOUND` |
| Response sai evidence contract | Không | `GatewayError`, CLI ghi fallback; không dùng dữ liệu đó | `FALLBACK_TOOL_INVALID_RESPONSE` |
| LLM lỗi / timeout / JSON hỏng | Không áp dụng: hệ thống không dùng LLM | Bộ luật là đường xử lý duy nhất | Không có |
| Source conflict | Không (không phải lỗi tạm thời) | Gọi `get_policy(data_sources)`: tracking của shipment được tin hơn bản ghi đơn; dùng `delivered_at` của shipment để quyết định trễ; ghi `data_conflicts` với `selected_source=shipment`, `resolution_code=SHIPMENT_TRACKING_AUTHORITATIVE`. Nếu không lấy được policy thì `selected_source=null`, `resolution_code=UNRESOLVED` | `policy_decided` `APPLY_DATA_SOURCES` |
| Invalid specialist result (ví dụ tổng capture dưới tiền hàng, thiếu payment đã bị trừ) | Không | Coordinator không đoán: hạ cấp thành `insufficient_evidence` với cause code mô tả lý do | `verification_completed` |

Kiểm thử offline: `day24 simulate` và `pytest`. Retry có giới hạn và idempotent; dữ liệu thiếu không bao giờ bị chuyển thành dữ liệu phỏng đoán.

## 6. Verification invariants

Verifier chạy sau khi coordinator ghép xong, không sửa cho đẹp mà hạ cấp (xuống `insufficient_evidence`, `needs_investigation`, hoàn 0) nếu một điều sau sai:

1. Tổng `refund_lines[].amount_brl` bằng `recommended_refund_brl` (làm tròn 2 chữ số); mọi số tiền tính bằng số nguyên cent.
2. `no_action` thì không có tiền hoàn; `action_required` thì có ít nhất một hành động.
3. Mọi `evidence_ref` trong output là ref thật nhận từ gateway trong case này.
4. `affected_entities.order_ids` khớp đơn của case (không có order lạ).
5. `insufficient_evidence` đi với confidence không quá 0,5 và không có dòng hoàn tiền.
6. `confidence` thuộc [0, 1].

Ràng buộc nghiệp vụ nằm ở coordinator: bên chịu trách nhiệm lấy từ `get_policy` (seller nếu seller bàn giao muộn hơn `shipping_limit_date` muộn nhất theo cả giờ, ngược lại hãng vận chuyển); tiền hoàn giao trễ bằng tổng `freight_value`; hoàn đầy đủ số đã capture cho đơn hủy hoặc hết hàng; refund đã `failed` thì hoàn lại đúng số tiền của refund đó; refund `pending` trong SLA thì không hoàn thêm.

## 7. Reproducibility

- Không dùng LLM nên không có model, seed hay nhiệt độ; kết quả xác định theo dữ liệu từ MCP.
- Python 3.11+, cài bằng `python -m pip install -e ".[dev]"`; phụ thuộc theo `pyproject.toml`.
- Chạy: `day24 mock-server` (terminal riêng, không `--fault-rate` cho lần chạy cuối) rồi `day24 run --note "final"`, `day24 validate`, `day24 package`, `day24 verify --mssv 2A202604018`.
- Số request mỗi lần chạy khoảng 424 cho 100 case, thời gian khoảng 17 giây với server local không lỗi; với `--fault-rate 0.2` khoảng 2 phút do backoff.
- Gateway gọi tuần tự từng case (không song song), giới hạn đồng thời 1; `MCP_API_KEY` đặt trong `.env`, không commit.
