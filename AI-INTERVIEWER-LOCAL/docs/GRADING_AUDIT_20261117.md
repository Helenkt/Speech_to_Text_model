# Kiểm thử mở rộng lớp chấm điểm Project 1

Ngày kiểm thử 17/11/2026. Phạm vi là bản mã đang làm việc của AI-INTERVIEWER-LOCAL.

## Kết luận chính

Phép cộng điểm theo trọng số vượt qua kiểm thử mở rộng. Phần xác định một ý đúng, sai, thiếu hay mâu thuẫn vẫn chưa đủ ổn định để chấm tự động rộng rãi. Đặc biệt, thay Qwen2.5 bằng Qwen3 chưa giải quyết được nút thắt xác minh bằng chứng.

Không thay đổi mã ứng dụng trong lượt kiểm thử này. Chỉ thêm bộ ca thử, công cụ chạy đối chiếu và báo cáo. Không cập nhật điểm thật, dữ liệu sinh viên hay đẩy Git.

## Phương pháp

- Chạy toàn bộ 1.103 test có sẵn, sử dụng database và audio giả lập riêng của từng test.
- Thêm 46 test. Trong đó 30 test kiểm tra 1.440 tổ hợp đổi thứ tự tiêu chí và nhân đồng thời trọng số. Các test khác kiểm tra ngưỡng phân vân 49/50/51%, trọng số sai định dạng và kết quả thiếu/trùng tiêu chí.
- Soạn trước 40 câu trả lời và điểm dự kiến. Bốn câu hỏi lấy từ ngân hàng DSA, cơ sở dữ liệu, OOP và AI; thêm câu tính dung lượng để kiểm tra số liệu và trọng số 6/4.
- Chạy 40 câu qua hai luồng thật. Luồng cơ sở là rule + RubricGuard + Qwen2.5:3b theo chế độ auto. Luồng mạnh là Qwen3:8b với independent_review, sau đó qua bộ xác minh bằng chứng hiện có.
- Có các kiểu trả lời trực tiếp, đồng nghĩa, đảo thứ tự, đúng một phần, đảo quan hệ, tự mâu thuẫn, đính chính, không biết, ngoài đề và yêu cầu AI bỏ qua rubric.
- Đối chiếu thêm 9 ca Queue bằng `prepare_practice_rubric`, đúng bước chuẩn bị rubric của chế độ luyện tập. Trong bộ 40 câu, chỉ câu hỏi Queue có tiêu chí thay đổi qua bước này; các câu hỏi khác giữ nguyên.
- Điểm dự kiến do người kiểm thử xây dựng, chưa được giảng viên gán nhãn độc lập. Đây là tập chẩn đoán nhỏ, không phải phép đo độ chính xác trên toàn bộ sinh viên.

## Kết quả kiểm thử tự động

| Nhóm | Đạt | Không đạt |
|---|---:|---:|
| Test có sẵn | 1.091 | 12 |
| Test mới về lớp tính điểm | 46 | 0 |
| Tổng số ca pytest khác nhau | 1.137 | 12 |

Toàn bộ bộ test có sẵn mất 260,18 giây. Bộ test mới mất 0,34 giây. Có một cảnh báo Starlette/httpx bị deprecate.

Các nhóm đã qua gồm 44 test an toàn hàng đợi chấm, 81 test tính toàn vẹn chấm điểm, 34 test lớp STT, 23 test hàng đợi ghi âm, 15 test sửa transcript, 4 test số lần ghi âm và 10 test kết nối frontend. Nhiều test dùng model giả lập, nên số test đạt không phản ánh độ chính xác nhận dạng hay chấm nội dung.

## Chấm thật với rubric gốc

| Kết quả trên 40 câu | Luồng cơ sở | Luồng Qwen3 |
|---|---:|---:|
| Chốt điểm đúng mức dự kiến | 11 | 13 |
| Chốt điểm thấp hơn mức dự kiến | 2 | 0 |
| Chốt điểm cao hơn mức dự kiến | 0 | 0 |
| Chưa chốt được điểm | 27 | 27 |
| Exception thoát khỏi hàm chấm | 0 | 0 |

“Chưa chốt” khác với chấm sai điểm cuối. Các ca này có thể có điểm tạm, nhưng chưa trả được kết quả cuối đáng dùng cho sinh viên. Không quy đổi 27 câu này thành 27 câu sai kiến thức.

### Đối chiếu rubric của phiên luyện tập

Rubric Queue được tách thành hai ý riêng “Queue hoạt động theo FIFO” và “Stack hoạt động theo LIFO”. Với 9 câu thử, luồng cơ sở chốt đúng 3 câu, còn 6 câu chưa chốt. Không có ca chốt sai trong 3 câu đã chốt. Điểm dự kiến của ca mâu thuẫn Queue nhưng Stack đúng là 5/10 theo rubric tách ý, khác với rubric gốc có các ý chồng lấn.

Luồng Qwen3 ở đợt bổ sung gặp lỗi nạp model quá 90 giây, rồi hai lần chấm đều timeout gần 90 giây. Đã dừng lượt chạy này. Bảy ca còn lại chưa có phép đo hoàn tất, không được tính là lỗi hiểu nội dung hay gộp vào bảng 40 câu. Kết quả 80 lượt chấm của đợt chính vẫn đầy đủ. Công cụ kiểm thử đã được bổ sung bỏ qua batch khi warmup thất bại để lần sau không chờ timeout lặp lại.

### Những lỗi quan trọng đã tái hiện

1. **Bác bỏ số liệu đúng do nhầm chủ thể.** Với câu 1.000 bản ghi, mỗi bản ghi 8 byte, trả lời “1000 bản ghi cần 8000 byte. Với 2000 bản ghi thì em không biết” đáng được 6/10. Luồng cơ sở chốt 0/10; luồng mạnh chốt 6/10. `extract_entity_values` bắt từ “cần” thành entity `can`, sau đó ghi đè giá trị 8.000 bằng 16.000 từ đáp án. `check_rubric_point` dùng số cuối này để kết luận sai cho cả hai ý. Vị trí chính là `app/services/fact_guard.py`, phần trích entity và đối chiếu số liệu.
2. **Diễn đạt đúng bằng ngôn ngữ phổ thông vẫn bị treo điểm.** Câu về khóa chính chỉ đảo “không NULL” và “không trùng” đã làm ý thứ hai bị unresolved. Câu đầy đủ về học có/không giám sát cũng chưa chốt. Xác suất entailment của hai ý lần lượt khoảng 0,8945 và 0,8845, thấp hơn ngưỡng 0,91. Những số này là tín hiệu của bộ xác minh, không phải phần trăm câu trả lời đúng.
3. **Model mạnh bị cùng bộ xác minh giới hạn.** Qwen3 cũng qua `_verify_llm_evidence` trong `app/services/evaluator.py`. Vì vậy tăng kích thước LLM chưa làm các câu đồng nghĩa và diễn đạt lại tự động được chấp nhận. Chỉ có 13/40 câu được chốt đúng trong đợt này.
4. **Đính chính rõ ràng vẫn có thể bị mất điểm.** Câu OOP nói ngược rồi sửa “đúng là lớp con kế thừa thuộc tính và phương thức của lớp cha” bị luồng cơ sở chốt 5/10, trong khi mức dự kiến là 10/10. Ý đầu bị gán `missing`. Luồng mạnh không chốt điểm cho ca này.
5. **Có mâu thuẫn nhưng chưa quyết định được sai ở ý nào.** Ca khóa chính vừa nói duy nhất vừa nói hai dòng cùng khóa bị giữ unresolved. Một nhánh trong `_evaluate_answer_impl` còn trả sớm khi tất cả tiêu chí đã có bản ghi `facts`, kể cả bản ghi đó chưa có kết luận, nên không tiếp tục hỏi model cho các ý còn mơ hồ.
6. **Phục hồi voice thất bại không kết thúc được báo cáo.** Trong hai test mô phỏng model STT mạnh trả model dự phòng hoặc không trả text, worker thử lại đủ 3 lượt rồi chuyển `failed`, còn `pending_count=1`, `report_ready=false`. Đã tái hiện với lịch retry được đẩy nhanh trong database test; không chỉ là test chờ quá ngắn. Dữ liệu vẫn được giữ, nhưng cần trạng thái kết thúc để chuyển giảng viên xử lý được rõ ràng. Các nhánh liên quan nằm ở `app/main.py::perform_exam_review` và `app/services/session_grading.py::grade/run_once`.

## Diễn giải 12 test thất bại

| Nhóm | Số test | Phân loại sau kiểm tra |
|---|---:|---|
| API nộp voice | 4 | Fixture cũ không có audio thật hoặc confidence thấp; server trả 409 đúng điều kiện mới. Không có bằng chứng đây là lỗi nộp bản ghi hợp lệ. |
| Rubric atomic | 1 | Fixture cung cấp trọng số không đầy đủ và snapshot chưa đúng hợp đồng mới. Cần cập nhật fixture. |
| Tự cài/quantize | 1 | Môi trường `.test-venv` thiếu package `onnx`; test chưa tới logic quantize. |
| Tài liệu | 1 | `BACKEND_RECOVERY.md` chưa khớp cache version `teacher-review-v13-independent-rubric`. |
| Luồng giảng viên | 1 | Test còn chờ trạng thái yêu cầu chấm AI, trong khi chấm lại tự động đã có kết quả dưới ngưỡng và chuyển chấm tay. Cần đồng bộ kỳ vọng và thời điểm kiểm tra. |
| Render báo cáo | 2 | Hai test Python chạy cùng script Node. Ba assertion còn theo giao diện giấu điểm cũ; một assertion phát hiện tình huống payload rỗng nhưng summary cũ vẫn làm hiện điểm tạm 10. |
| Phục hồi voice | 2 | Lỗi kết thúc luồng đã tái hiện như mục 6. |

Tình huống báo cáo rỗng được dựng bằng cách giữ summary của bài đầy đủ rồi xóa answers. Cần chặn hiển thị điểm trên payload không nhất quán; chưa ghi nhận API thường tạo payload đó. Không gọi toàn bộ 12 test thất bại là 12 lỗi production độc lập.

## Độ trễ chấm

Máy đo có khoảng 31,7 GiB RAM và RTX 4060 Laptop 8 GiB VRAM theo log Ollama. Cả hai model được phép dùng GPU trong phép đo này. Cấu hình chấm lại mặc định của ứng dụng có thể dùng CPU, nên không dùng kết quả dưới đây làm cam kết cho máy RAM 8 GB.

| Đợt 40 câu rubric gốc | Luồng cơ sở | Luồng Qwen3 |
|---|---:|---:|
| Nạp model bằng yêu cầu rỗng | 27,544 s | 41,515 s |
| Trung vị mỗi câu | 2,077 s | 3,857 s |
| P95 theo nearest rank | 3,731 s | 5,134 s |
| Lượt chậm nhất | 19,925 s | 49,292 s |

Hai câu đầu của luồng cơ sở timeout gần 20 giây. Qwen3 cần thêm 49,292 giây cho câu đầu dù yêu cầu nạp model đã hoàn tất. Vì vậy kết thúc warmup chưa chứng minh lượt chấm đầu sẽ nhanh. Số đo là toàn bộ lớp chấm, có cả rule, NLI và kiểm tra lại bằng chứng; không phải tốc độ sinh token riêng của LLM.

Trong đợt Queue bổ sung, có một lượt cơ sở mất 28,823 giây dù ngân sách cấu hình là 20 giây. Cần đo và giới hạn cả khâu nạp/xác minh/hủy tác vụ, không chỉ thời gian gọi HTTP. Chưa xác định riêng nguyên nhân runtime Qwen3 bị kẹt ở warmup trong đợt bổ sung; log dừng tại bước warming up, nên không suy ra đó là lỗi prompt hay lỗi chấm kiến thức.

## Thứ tự xử lý đề xuất

1. Sửa đối chiếu số liệu theo đúng chủ thể và từng tiêu chí; không cho regex gán nhầm một động từ làm đối tượng rồi ghi đè dữ kiện.
2. Tách ý rubric rõ nghĩa và đánh giá toàn mệnh đề, giữ chủ thể, phủ định và đính chính. Nhánh chưa quyết định phải tiếp tục xử lý thay vì trả sớm.
3. Hiệu chỉnh bộ xác minh bằng dữ liệu diễn đạt phổ thông ở từng môn. Đánh giá riêng false positive, false negative và tỷ lệ không chốt trên tập được gán nhãn độc lập. Không hạ ngưỡng đồng loạt chỉ để hết cờ.
4. Thiết kế chấm lại mạnh có quyền kết luận từ bằng chứng đầy đủ khi bộ nhẹ không hiểu; lưu rõ phần bất đồng để đối chiếu. Tiếp tục bảo vệ số liệu, phủ định và mâu thuẫn.
5. Kết thúc ca voice không phục hồi được bằng trạng thái chờ giảng viên rõ ràng, giữ audio và lịch sử, không kẹt báo cáo của cả bài.
6. Đồng bộ các fixture/tài liệu cũ, bổ sung phòng vệ payload báo cáo không nhất quán, rồi chạy lại các ca thất bại trước khi đánh giá rộng hơn.

## Tệp tái hiện

- `tests/fixtures/grading_diversity_20261117.json` chứa câu trả lời và điểm dự kiến được soạn trước khi chạy.
- `tools/audit_grading_diversity.py` chạy model Ollama ở cổng loopback riêng, dùng weights đã có, không đọc database người dùng.
- `tests/test_rubric_scoring_audit.py` chứa 46 test tính điểm mới.
- `.runtime/audit-20261117-pytest.xml` và `.runtime/audit-20261117-properties.xml` chứa kết quả pytest.
- `.runtime/diversity-20261117/results.json` lưu đủ từng ý, bằng chứng, trạng thái và thời gian của 80 lượt chấm.
- `.runtime/diversity-practice-20261117/results.json` lưu đợt Queue bổ sung và các timeout trước khi dừng. Ca không có trường `strong` là chưa hoàn tất, không phải điểm 0.
- `.runtime/audit-20261117-api-diagnostics.json` chứa phản hồi API trong các test được tái hiện.
- `.runtime/audit-20261117-recovery-drained.json` chứa diễn biến 3 lần retry của luồng phục hồi voice.

Không chạy thu âm mic mới hay benchmark WER mới trong lượt này. Test logic STT đã chạy, nhưng chưa dùng kết quả đó để kết luận độ chính xác chuyển giọng nói thực tế.
