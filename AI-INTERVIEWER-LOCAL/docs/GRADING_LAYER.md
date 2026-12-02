# Lớp chấm điểm Project 1

Phiên bản phép tính `weighted-criteria-v1`. Backend dùng `RubricScorer` cho
kết quả đối chiếu từ model và cho báo cáo đọc từ dữ liệu đã lưu.

## Luồng xử lý

```mermaid
flowchart TD
    A[Transcript đã xác nhận và rubric của câu hỏi] --> B[Kiểm tra tiêu chí, trọng số và phiên bản rubric]
    B --> C[Đối chiếu chủ thể, quan hệ, phủ định và mâu thuẫn]
    C --> D{Còn ý chưa xác định?}
    D -->|Có| E[Transformer đối chiếu các ý còn lại với toàn bộ câu trả lời]
    E --> F{Còn ý cần phân tích?}
    F -->|Có| G[LLM phân tích ý và trích dẫn bằng chứng]
    G --> H[Xác minh bằng chứng và toàn bộ ngữ cảnh]
    D -->|Đã đủ| I[RubricScorer cộng điểm theo trọng số]
    F -->|Đã đủ| I
    H --> I
    I --> J[Lưu kết quả từng ý và trạng thái xử lý]
    J --> K[Báo cáo luyện tập]
    J --> L[Luồng thi đối chiếu lượt mạnh và quyết định của giảng viên]
```

Rubric được kiểm tra trước khi gọi model. Khi chỉ chuyển một số ý sang
Transformer hoặc LLM, view suy luận giữ trọng số và quy tắc tiêu chí đơn.
Kết quả được ghép về rubric đầy đủ trước khi cộng điểm.
Transcript đầy đủ đi cùng mỗi view để kiểm tra câu giải thích và mâu thuẫn.

## Quy tắc điểm

Mỗi ý nhận tối đa `10 × trọng số ý / tổng trọng số câu`.

| Kết luận từng ý | Phần điểm được cộng |
|---|---|
| Đúng và đủ ý | Toàn bộ điểm của ý |
| Thiếu ý hoặc nói rõ chưa biết | 0 |
| Sai quan hệ hoặc có mâu thuẫn đã xác minh | 0 cho ý đó |
| Còn nghi ngờ về bằng chứng | Điểm tạm giữ phần đã xác minh, lưu khoảng điểm còn có thể đạt |
| Tiêu chí cũ có nhãn đúng một phần | Giữ chính sách nửa điểm của dữ liệu cũ |
| Tiêu chí đơn có nhãn đúng một phần | Tiếp tục xác minh tiêu chí |

Ví dụ rubric có trọng số 6, 3, 1. Câu trả lời đúng ý đầu, mâu thuẫn ở ý thứ
hai và thiếu ý thứ ba nhận 6/10. Nếu ý cuối còn nghi ngờ, điểm tạm là 6/10,
khoảng điểm là 6–7. Tổng trọng số luôn gồm đủ ba ý.

`uncertainty_flag` bật khi tổng trọng số chưa xác minh lớn hơn 50%.
Đây là tỷ lệ trọng số còn phân vân. Xác suất model được lưu riêng.

## Trạng thái đầu ra

`evaluate_answer` bổ sung `scoring_decision` với điểm thang 10, các tiêu chí,
điểm chắc chắn, khoảng điểm và `decision_state`.
`question_breakdown` dùng cùng phép tính khi đọc kết quả đã lưu và đối chiếu
điểm lưu với rubric.

| decision_state | Cách xử lý |
|---|---|
| graded | Đủ kết luận từng ý để tính điểm |
| estimated | Có điểm tạm và ý cần xác minh |
| retry | Lỗi model hoặc bộ xác minh, hàng đợi thử lại |
| needs_audio | Cần xử lý lại độ tin cậy transcript |
| pending | Lượt chấm đang chờ hoặc đang chạy |
| invalid_assessment | Kết quả tiêu chí thiếu, trùng hoặc sai cấu trúc |

Các trường `score` cũ và dữ liệu cơ sở dữ liệu dùng thang 100. Phần điểm theo
rubric và báo cáo dùng thang 10. Lỗi kỹ thuật giữ điểm đã xác minh của từng ý
để đối chiếu và để hệ thống thử lại phần còn thiếu.

Luyện tập sử dụng luồng AI và báo cáo cuối phiên. Thi có lượt chấm mạnh độc lập
và quyết định giảng viên. Mỗi lượt giữ đánh giá riêng và áp dụng cùng trọng số.
Điểm tổng giảng viên đã quyết định được lưu cùng lịch sử chấm.

## Phạm vi kiểm chứng

Lớp này thực hiện xác nhận cấu trúc và tính điểm bằng Python, sử dụng các model
đã có. Chất lượng hiểu câu trả lời vẫn phụ thuộc vào rubric, chất lượng STT,
Transformer, LLM và bộ xác minh bằng chứng.

Kiểm thử bao gồm các tổ hợp đúng, thiếu, sai, mâu thuẫn, chưa rõ, đúng một phần,
trọng số không đều, lỗi model, rubric có phiên bản, ghép kết quả nhiều bộ chấm,
và tính nhất quán với báo cáo. Các câu diễn đạt ngoài miền đã kiểm thử cần tiếp
tục được đánh giá bằng bộ câu trả lời độc lập có nhãn.

### Kết quả ngày 17/11/2026

369 ca kiểm thử chức năng đạt. Một ca kiểm tra toàn bộ 125 tổ hợp kết luận
cho ba tiêu chí có trọng số 6, 3, 1, đối chiếu phép tính lúc chấm với báo cáo.

Trong bộ 10 câu văn bản về Stack và huấn luyện mạng neural, bộ chấm thường
chốt đúng 8 câu có ý xác định. Hai câu mơ hồ bị hết thời gian khoảng 20 giây.
Lần chạy đầy đủ bằng Qwen3:8b chốt đúng 9 câu. Sau khi bổ sung xác minh lời
bỏ trống từng ý, chạy lại bốn ca trọng tâm qua Qwen3:8b và bộ xác minh.

| Ca | Điểm chuẩn | Điểm nhận được | Thời gian xử lý |
|---|---:|---:|---:|
| Stack sai thứ tự, đúng PUSH/POP | 4 | 4 | 64,923 giây |
| Stack mơ hồ | 0 | 0 | 24,594 giây |
| Stack tự mâu thuẫn, bỏ trống thao tác | 0 | 0 | 2,392 giây |
| Huấn luyện neural network, câu trả lời mơ hồ | 0 | 0 | 2,334 giây |

Phép thử dùng model local và cho phép GPU RTX 4060 Laptop. Thời gian trên đo
lệnh chấm sau bước nạp Ollama bằng yêu cầu rỗng, còn gồm khởi tạo xử lý thực
và nạp bộ xác minh khi được gọi lần đầu. Bộ mẫu này kiểm tra hồi quy trên hai
chủ đề. Cần thêm dữ liệu có nhãn ở các môn khác để đo độ chính xác tổng quát.

Kết quả local nằm trong `.runtime/grading-redesign-fe049d8b/results.json`
và `.runtime/grading-redesign-focused-7f297f49/results.json`.
