# LAN Chat & File Sharing

Ứng dụng chat ngang hàng (peer-to-peer) trên console, dùng socket gốc của Python:
- **UDP**: phát hiện peer, trạng thái online/away (broadcast cổng 9999, mỗi 3 giây).
- **TCP**: chat và gửi/nhận file.

## Cài đặt

Yêu cầu: Python 3.8+.

```bash
pip install prompt_toolkit
```

## Chạy

```bash
python code_socket.py --name <tên> [--port <cổng TCP>]
```

Mặc định `--port 5000`. Ví dụ:

```bash
python code_socket.py --name Quan
```

File nhận được lưu trong `downloads/<tên>/`.

## Lệnh

| Lệnh | Mô tả |
| --- | --- |
| `/list` | Danh sách người online |
| `/chat <tên\|số>` | Mở chat (hoặc chuyển sang chat đang mở) |
| `<văn bản>` | Gửi tin cho người đang chat |
| `/send <file>` | Gửi file cho người đang chat |
| `/leave` | Đóng chat hiện tại |
| `/status <online\|away>` | Đổi trạng thái |
| `/help` | Xem lệnh |
| `/quit` | Thoát |

## Kiểm thử

**Trên một máy**: mở nhiều terminal, mỗi cái một cổng TCP khác nhau.

```bash
python code_socket.py --name A --port 5001
python code_socket.py --name B --port 5002
python code_socket.py --name C --port 5003
```

**Nhiều máy**: cùng một mạng LAN/Wi-Fi, chạy mỗi máy một peer.

Kịch bản gợi ý:
1. `/list`: thấy các peer khác trong khoảng 3 giây.
2. Tắt một peer: sau khoảng 10 giây các peer còn lại báo `went offline`.
3. `/chat B`, gửi tin hai chiều; nhận tin từ người khác sẽ hiện `New message from X (n unread)`.
4. `/send <file>` khi đang chat: toolbar hiện %, chat vẫn dùng được.
5. Tắt peer nhận giữa lúc gửi file: hai bên báo lỗi, file `.part` bị xóa.

## Lưu ý

- Windows: cho phép Python qua Firewall, nếu không sẽ không nhận được broadcast.
- Wireshark trên một máy Windows: chọn **Npcap Loopback Adapter**; lọc `udp.port == 9999` hoặc `tcp.port == 5000`.
- Broadcast chỉ hoạt động trong cùng mạng con.
