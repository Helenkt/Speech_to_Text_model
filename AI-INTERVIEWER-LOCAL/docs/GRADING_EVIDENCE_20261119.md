# Đối chiếu bằng chứng khi chấm Project 1

Ngày 19/11/2026. Đơn vị đo là một câu trả lời với thang điểm 10. Điểm dự kiến do người kiểm thử đặt trước từng lần chạy. Các phép đo dùng transcript và hai model Ollama cục bộ. Thời gian và độ chính xác nhận dạng giọng nói nằm ngoài phép đo.

## Kết quả chấm

| Bộ kiểm tra | Luồng cơ bản khớp điểm | Luồng Qwen3 khớp điểm |
|---|---:|---:|
| 40 câu với rubric gốc, lần trước | 18/40 | 17/40 |
| Cùng 40 câu, sau thay đổi | 24/40 | 25/40 |
| 9 câu với rubric luyện tập Queue/Stack, lần trước | 6/9 | 2/9 |
| Cùng 9 câu, sau thay đổi | 9/9 | 9/9 |
| 4 ví dụ nghiệm thu đã thống nhất | 4/4 | 4/4 |
| 12 câu bổ sung ở bốn môn, sau sửa và chạy lại | 4/12 | 4/12 |

Trong bộ 40 câu, 16 câu của luồng cơ bản và 15 câu của luồng Qwen3 còn chờ xác minh. Tất cả các câu đã chốt đều khớp mức dự kiến. Hai luồng dùng chung bước kiểm tra quan hệ sau khi đánh giá. Nhận định ban đầu của Qwen được lưu theo từng tiêu chí để giảng viên có thể đối chiếu.

Với rubric luyện tập chia đều điểm giữa Queue và Stack, câu đảo thứ tự trình bày đạt 10/10, chỉ đúng Queue đạt 5/10, tự mâu thuẫn về Queue nhưng đúng Stack đạt 5/10, còn tự sửa đúng và giải thích đúng cả hai đạt 10/10. Khi hai quan hệ nằm trong cùng một câu nói, hệ thống giữ riêng đoạn có chủ thể rõ và giữ đủ ngữ cảnh cho các diễn đạt như “thì ngược lại”.

Trong 12 câu bổ sung, hai luồng đều chốt đúng ba ví dụ về `this/self` và một câu trả lời “chưa biết”. Tám câu còn lại về thứ tự Topo, hành vi khóa ngoại và lan truyền ngược vẫn cần xác minh. Hai câu OOP từng bị luồng cơ bản chấm 0 trong lần thử đầu. Một ví dụ về môn tiên quyết từng bị Qwen3 chấm 0 cũng đã chuyển sang chờ xác minh. Các ví dụ này đã được dùng để chẩn đoán và sửa nên kết quả chạy lại chỉ đo hồi quy.

Trên 40 câu dùng rubric gốc, thời gian chấm trung vị của lượt đo lần lượt là 1,01 giây và 1,99 giây. Phân vị 95 lần lượt là 2,71 giây và 4,51 giây. Máy đo cho phép dùng GPU và hai model đã được nạp trước khi chấm. Ứng dụng lưu điểm đã xác nhận và các tiêu chí còn chờ trong báo cáo luyện tập. Khi thử lại sau lỗi kỹ thuật, backend chỉ gửi các tiêu chí chưa chốt.

Sau khi dùng chung phép đối chiếu số lượng và đơn vị cho luồng chấm lại, đã chạy riêng bốn câu định lượng với hai model. Cả hai chốt 6/10 cho câu đúng một ý và 0/10 cho câu tính sai. Cả hai còn treo ở đáp án dùng toàn chữ số viết bằng lời. Với câu ngoài đề, luồng cơ bản chuyển từ 0 sang chờ xác minh trong lần chạy riêng, còn luồng Qwen3 vẫn trả 0.

Lượt pytest toàn dự án ghi nhận 1.204 test đạt và 10 test lỗi đã có từ trước. Nhóm kiểm tra liên quan sau thay đổi cuối về số lượng có 378 test đạt.

## Bản fine-tune thử

Checkpoint FP32 gốc và bản fine-tune được so trên cùng 48 cặp phát biểu và tiêu chí giữ lại, gồm tiếng Việt và tiếng Anh. Dữ liệu huấn luyện có 108 cặp, gồm 12 cặp tiếng Việt bổ sung về hướng quan hệ, phủ định và ý liên quan nhưng chưa trả lời yêu cầu. Tập chọn checkpoint có 48 cặp khác. Dữ liệu được soạn cho kiểm thử và huấn luyện, chưa được giảng viên gán nhãn độc lập trên bài thi thật.

| Chỉ số trên tập giữ lại | Checkpoint gốc | Bản thử |
|---|---:|---:|
| Số mẫu phân đúng quan hệ | 29/48 | 33/48 |
| F1 trung bình theo ba nhãn | 0,562 | 0,691 |
| Phát biểu mâu thuẫn bị nhận nhầm là đúng | 4/16 | 5/16 |

Trên phép thử riêng về Queue, bản thử vẫn gán nhãn trung lập cho cả phát biểu đúng và phát biểu đảo thứ tự. Vì rủi ro cộng oan tăng, ứng dụng tiếp tục dùng checkpoint đang có. Mức khớp trên từng cặp phát biểu và điểm cuối của cả câu là hai phép đo riêng.

## Chạy lại

Chạy từ thư mục `AI-INTERVIEWER-LOCAL`. Gán `$modelsRoot` bằng đường dẫn thư mục cài đặt chứa `tools/ollama` và `models`. Dùng môi trường chạy ứng dụng cho lệnh đầu và môi trường có thư viện huấn luyện cho hai lệnh sau. Mỗi lượt dùng một thư mục kết quả mới.

```powershell
python tools/audit_grading_diversity.py $modelsRoot .runtime/audit-moi --with-criterion-cases
python tools/build_bilingual_rubricguard_pilot.py --authored-training --criterion-pairs --output-dir .runtime/pilot-moi/data
python tools/finetune_rubricguard.py --base-model "$modelsRoot/models/rubricguard-finetuned-20261016" --data-dir .runtime/pilot-moi/data --output-dir .runtime/pilot-moi/checkpoint --device cpu --threads 3 --epochs 4 --patience 2 --max-length 192 --learning-rate 0.00002 --no-augment
```
