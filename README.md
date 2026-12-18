# LAN Chat & File Sharing

Ứng dụng chat ngang hàng (peer-to-peer) chạy trên console, viết bằng Python với socket gốc. Không có server trung tâm: mỗi máy vừa nhận kết nối vừa chủ động kết nối tới máy khác.

- **UDP** (cổng 9999): tự phát hiện các máy trong LAN và trạng thái online/away.
- **TCP** (cổng `--port`, mặc định 5000): chat và gửi/nhận file.

Đồ án môn Mạng máy tính, Trường ĐH Khoa học Tự nhiên, ĐHQG-HCM.
Nhóm: 25120412 Lê Tuấn Phong, 25120408 Nguyễn Tiến Phát.

## Tính năng

- Tự thấy các peer trong cùng mạng sau khoảng 3 giây; báo khi có người online, đổi trạng thái hoặc offline (sau 10 giây không nghe thấy).
- Chat với nhiều người cùng lúc. Tin từ người không phải partner hiện tại được giữ lại và báo số tin chưa đọc.
- Tin đến khi đang gõ được chèn phía trên, không làm mất chữ đang gõ.
- Gửi file chạy trong thread riêng nên vẫn chat được trong lúc gửi; thanh trạng thái hiện % tiến trình.
- Đứt kết nối, peer tắt đột ngột, gửi file dở dang hay lệnh sai đều chỉ báo lỗi, không làm chương trình dừng. File nhận dở bị xóa.

## Yêu cầu

- Python 3.8 trở lên (Windows, Linux hoặc macOS).
- `prompt_toolkit`: bắt buộc, dùng cho dòng nhập.
- `psutil`: nên cài. Có nó, chương trình gửi broadcast qua từng card mạng; thiếu nó thì phải đoán subnet là /24 và dễ không thấy nhau trên máy có nhiều card mạng (VPN, máy ảo...).

## Cài đặt

```bash
python -m pip install prompt_toolkit psutil
```

Trên Windows, nếu lệnh `python` hoặc `pip` không được nhận, dùng `py` thay cho `python`:

```bash
py -m pip install prompt_toolkit psutil
```

## Chạy

```bash
python code_socket.py --name <tên> [--port <cổng TCP>]
```

| Tham số | Bắt buộc | Mặc định | Ý nghĩa |
| --- | --- | --- | --- |
| `--name` | có | | Tên hiển thị, nên khác tên các máy khác |
| `--port` | không | 5000 | Cổng TCP nhận chat và file |

Ví dụ:

```bash
python code_socket.py --name Quan
```

File nhận được lưu trong `downloads/<tên của bạn>/`, thư mục được tạo tự động. Trùng tên thì file mới được đánh số, ví dụ `slides_1.pdf`.

## Lệnh

| Lệnh | Mô tả |
| --- | --- |
| `/list` | Danh sách người online: số thứ tự, tên, IP, trạng thái |
| `/chat <tên\|số>` | Mở chat, hoặc chuyển sang chat đang mở và xem tin chưa đọc |
| `<văn bản>` | Gửi tin cho người đang chat |
| `/send <file>` | Gửi file cho người đang chat. Đường dẫn có dấu cách thì đặt trong ngoặc kép |
| `/leave` | Đóng chat hiện tại |
| `/status <online\|away>` | Đổi trạng thái |
| `/help` | Xem lệnh |
| `/quit` hoặc Ctrl+C | Thoát |

Ví dụ một phiên làm việc:

```text
[*] Quan | Listening on TCP port 5000 | Broadcasting on UDP port 9999
[*] Minh is online (192.168.1.12)
> /list
  1. Minh       (192.168.1.12)  online
> /chat Minh
[*] Connected to Minh (192.168.1.12:5000)
[Quan] Hi Minh
[Minh] Gửi mình slides nhé
> /send "slides demo.pdf"
[*] Sending slides demo.pdf (2.4 MB) to Minh ...
[*] Sent slides demo.pdf ... 100%  Done.
```

## Giao thức

**UDP**: mỗi 3 giây (và ngay khi đổi trạng thái) gửi một datagram broadcast tới cổng 9999:

```text
HELLO|<tên>|<cổng TCP>|<online|away>
```

IP của peer lấy từ địa chỉ nguồn của gói. Gói sai định dạng hoặc của chính mình bị bỏ qua.

**TCP**: mỗi thông điệp bắt đầu bằng một dòng header kết thúc bằng `\n`. Bên nhận đọc header rồi đọc đúng số byte ghi trong header.

| Header | Dữ liệu theo sau | Ý nghĩa |
| --- | --- | --- |
| `CHAT\|<tên>` | | Mở kết nối chat |
| `MSG\|<độ dài>` | `<độ dài>` byte UTF-8 | Một tin nhắn |
| `BYE` | | Rời chat |
| `FILE\|<người gửi>\|<size>\|<tên file>` | `<size>` byte | Gửi file, mỗi file một kết nối riêng |
| `OK` | | Bên nhận đã lưu đủ file |

Giới hạn an toàn: header tối đa 1024 byte, tin nhắn tối đa 1 MB, chờ header đầu tiên tối đa 10 giây, truyền file timeout 15 giây.

## Kiểm thử

**Trên một máy**: mở nhiều cửa sổ terminal, mỗi cửa sổ một cổng TCP khác nhau.

```bash
python code_socket.py --name A --port 5001
python code_socket.py --name B --port 5002
python code_socket.py --name C --port 5003
```

**Trên nhiều máy**: các máy nối cùng một mạng LAN/Wi-Fi (cùng subnet), mỗi máy chạy một peer, có thể dùng chung cổng 5000.

Các kịch bản và kết quả mong đợi:

| # | Thao tác | Kết quả mong đợi |
| --- | --- | --- |
| 1 | Bật 2–3 peer, gõ `/list` | Thấy nhau trong khoảng 3 giây |
| 2 | `/status away` trên A | B báo `A is now away` ngay; `/list` trên B hiện `away` |
| 3 | Tắt hẳn một peer (đóng cửa sổ) | Các peer còn lại báo `went offline` sau khoảng 10 giây |
| 4 | A `/chat B`, hai bên gửi tin | Tin hiện ngay ở cả hai phía |
| 5 | C nhắn A trong khi A đang chat với B | A thấy `New message from C (n unread)`; `/chat C` in lại các tin chưa đọc |
| 6 | Đang gõ dở thì có tin đến | Tin hiện phía trên, chữ đang gõ vẫn còn |
| 7 | `/send <file lớn>` rồi chat tiếp | Thanh trạng thái hiện %; chat vẫn chạy; file nhận mở được |
| 8 | Tắt bên nhận giữa lúc gửi file | Bên gửi báo `Sending ... failed` |
| 9 | Tắt bên gửi giữa lúc gửi file | Bên nhận báo `Receiving ... failed`, file `.part` bị xóa |
| 10 | Tắt partner khi đang chat | Báo `closed the chat` hoặc `disconnected`, quay về prompt |
| 11 | `/chat` tới peer vừa tắt | Báo `Không kết nối được tới ...` |
| 12 | `/send` file không tồn tại, gõ lệnh sai | Báo lỗi ngắn, chương trình vẫn chạy |
| 13 | Chạy 2 peer cùng cổng TCP trên một máy | Peer sau báo `Không mở được cổng TCP` và thoát |

**Wireshark**:

- Trên một máy Windows: chọn adapter **Npcap Loopback Adapter** (Adapter for loopback traffic capture).
- Trên LAN: chọn card mạng đang dùng (Wi-Fi hoặc Ethernet).
- Bộ lọc: `udp.port == 9999` để xem gói HELLO, `tcp.port == 5000` để xem bắt tay ba bước và các gói `CHAT`/`MSG`.

## Xử lý sự cố

**Các máy không thấy nhau**

- Lần chạy đầu, Windows hỏi quyền mạng cho Python: chọn cho phép trên mạng **Private**. Nếu lỡ chặn, mở PowerShell bằng quyền Administrator và chạy:
  ```powershell
  netsh advfirewall firewall add rule name="LAN Chat UDP" dir=in action=allow protocol=UDP localport=9999
  netsh advfirewall firewall add rule name="LAN Chat TCP" dir=in action=allow protocol=TCP localport=5000-5010
  ```
- Cài `psutil`, hoặc tắt các VPN như Radmin VPN, Cloudflare WARP, Hamachi. Card mạng ảo có thể khiến broadcast không đi ra LAN thật.
- Broadcast chỉ đi trong cùng subnet. Wi-Fi công cộng hoặc mạng trường bật chế độ cô lập máy (client isolation) sẽ chặn; khi đó dùng hotspot điện thoại.

**Lỗi khác**

- `'pip' is not recognized`: dùng `py -m pip install ...`.
- `Không mở được cổng TCP`: cổng đang bị chương trình khác dùng, chạy lại với `--port` khác.
- Không gõ được hoặc hiển thị lỗi: dùng Windows Terminal, PowerShell hoặc cmd; tránh terminal tích hợp của một số IDE.

## Giới hạn

- Mỗi máy nên dùng một tên riêng. Hai máy trùng tên sẽ chỉ hiện một trong `/list`.
- File gửi tới được nhận tự động, không cần xác nhận.
- Nếu chương trình bên nhận bị tắt cưỡng bức (kill, mất điện), file `.part` dở dang có thể còn lại trong `downloads/` và cần xóa tay.

## Cấu trúc

```text
code_socket.py      Mã nguồn duy nhất
README.md           Tài liệu này
downloads/<tên>/    File nhận được (tự tạo khi chạy)
```
