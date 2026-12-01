# Ultimate Library Plus

<img src="icon.png" width="96" alt="icon">

Ứng dụng Windows (Python + PyQt6) bổ trợ cho Rekordbox: dọn và sắp xếp thư viện nhạc trước khi import.
A Windows companion app for Rekordbox that tidies and organizes a DJ music library.

## Cài đặt
Tải `UltimateLibraryPlus-Setup-x.y.z.exe` ở mục **Releases** rồi chạy. File chưa ký số nên Windows SmartScreen có thể cảnh báo.
Bản portable (`.zip`): giải nén rồi chạy `UltimateLibraryPlus.exe`.
Hiện hỗ trợ Rekordbox; dự định hỗ trợ thêm Serato, Traktor.

## Tính năng
- Ghi key Camelot vào Title, bỏ dấu, nhúng cover
- Tìm file trùng theo tên, thời lượng, fingerprint
- Player có sóng RGB, duyệt theo rekordbox.xml hoặc thư mục
- Playlist riêng: kéo thả, gộp, xếp theo tên / Key / BPM
- Xuất playlist qua rekordbox XML (nhập lại không bị nhân thành "(1)"), hoặc m3u8 / m3u / pls
- Đổi tên file, sửa tag
- Giao diện Việt / Anh, sáng / tối, màu kiểu Monet

![Các bảng màu](docs/themes.png)

App không ghi vào database của Rekordbox. Một số chức năng ghi trực tiếp vào file nhạc: hãy sao lưu trước.

## Chạy từ mã nguồn
    pip install -r requirements.txt
    python KeyPrefix.py

## Đóng gói
Chạy `build_exe.bat`, kết quả nằm trong `dist\UltimateLibraryPlus\`.
Tạo bộ cài: cài Inno Setup rồi chạy `build_installer.bat`, kết quả nằm trong `installer\`.

Đẩy tag `v1.0.0` lên GitHub thì Actions tự build và đăng bộ cài vào Releases.

## Test
    python test_dups.py

## Giấy phép
GPL-3.0 (xem file LICENSE). Dự án dùng PyQt6, mutagen, FFmpeg, Chromaprint theo giấy phép riêng của từng thư viện.
Không liên kết với AlphaTheta / Pioneer DJ, Serato hay Native Instruments. Tên sản phẩm là nhãn hiệu của chủ sở hữu.
