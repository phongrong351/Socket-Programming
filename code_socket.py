import argparse
import itertools
import ipaddress
import os
import re
import socket
import threading
import time

from prompt_toolkit import PromptSession
from prompt_toolkit.patch_stdout import patch_stdout

try:
    import psutil
except ImportError:
    psutil = None

UDP_PORT = 9999
CHUNK = 64 * 1024
MAX_MSG = 1 << 20        # 1 MB

# Người dùng hiện tại (gán trong main)
my_name = ""
my_port = 0
my_status = "online"
download_dir = ""

# Dữ liệu dùng chung giữa các thread, truy cập qua lock
peers = {}          # tên -> {"ip", "port", "status", "last_seen"}
conns = {}          # tên -> socket đang chat
unread = {}         # tên -> danh sách tin chưa đọc
partner = None      # người đang chat cùng
transfers = {}      # mã lượt truyền -> [nhãn, byte đã xong, tổng byte]
transfer_ids = itertools.count()
receiving = {}      # file .part -> socket đang nhận
lock = threading.RLock()


def start_thread(function, *args):
    threading.Thread(target=function, args=args, daemon=True).start()


def is_number(text):
    return text.isascii() and text.isdigit()


# --- Giao thức TCP: mỗi header là một dòng kết thúc bằng '\n' ---
#   CHAT|<tên>                    mở kết nối chat
#   MSG|<độ dài>                  + nội dung UTF-8
#   BYE                           rời chat
#   FILE|<tên>|<size>|<tên file>  + dữ liệu file (kết nối riêng)
#   OK                            bên nhận đã lưu đủ file
def read_line(reader):
    """Đọc 1 dòng header; None nếu kết nối đóng hoặc dòng không hợp lệ."""
    line = reader.readline(1025)
    if not line.endswith(b"\n"):
        return None
    return line[:-1].decode(errors="replace")


def close_socket(sock):
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass
    sock.close()


# --- UDP: phát hiện peer ---
def local_ipv4_nets():
    """(IP, địa chỉ broadcast) của từng giao diện IPv4."""
    nets = []
    if psutil:
        for infos in psutil.net_if_addrs().values():
            for info in infos:
                if (info.family != socket.AF_INET or not info.netmask
                        or info.address.startswith("127.")):
                    continue
                try:
                    net = ipaddress.ip_network(f"{info.address}/{info.netmask}",
                                               strict=False)
                except ValueError:
                    continue
                if net.prefixlen < 31:
                    nets.append((info.address, str(net.broadcast_address)))
    else:                                 # không có psutil: giả định subnet /24
        try:
            for ip in socket.gethostbyname_ex(socket.gethostname())[2]:
                if not ip.startswith("127."):
                    nets.append((ip, ip.rsplit(".", 1)[0] + ".255"))
        except OSError:
            pass
    return nets


def send_presence():
    """Gửi HELLO qua mọi giao diện mạng."""
    packet = f"HELLO|{my_name}|{my_port}|{my_status}".encode()
    sources = [(ip, {bcast, "255.255.255.255"}) for ip, bcast in local_ipv4_nets()]
    sources.append(("", {"127.255.255.255", "255.255.255.255"}))   # loopback
    for ip, targets in sources:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            sock.bind((ip, 0))
            for target in targets:
                try:
                    sock.sendto(packet, (target, UDP_PORT))
                except OSError:
                    pass
        except OSError:
            pass
        finally:
            sock.close()


def udp_broadcaster():
    while True:
        send_presence()
        time.sleep(3)


def udp_listener():
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    if hasattr(socket, "SO_REUSEPORT"):
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
    sock.bind(("", UDP_PORT))

    while True:
        try:
            data, address = sock.recvfrom(1024)
            tag, name, port, status = data.decode(errors="ignore").split("|")
            if not is_number(port):
                continue
            port = int(port)
        except (OSError, ValueError):
            continue
        if (tag != "HELLO" or not name.isprintable() or not name or name == my_name
                or not 1 <= port <= 65535 or status not in ("online", "away")):
            continue

        with lock:
            old = peers.get(name)
            peers[name] = {"ip": address[0], "port": port, "status": status,
                           "last_seen": time.time()}
        if old is None:
            print(f"[*] {name} is online ({address[0]})")
        elif old["status"] != status:
            print(f"[*] {name} is now {status}")


def remove_offline_peers():
    """Xóa peer im lặng quá 10 giây."""
    while True:
        with lock:
            offline = [name for name, peer in peers.items()
                       if time.time() - peer["last_seen"] > 10]
            for name in offline:
                del peers[name]
        for name in offline:
            print(f"[*] {name} went offline")
            with lock:
                sock = conns.get(name)
            if sock and remove_connection(name, sock):
                print(f"[*] {name} disconnected")
        time.sleep(1)


# --- TCP: chat ---
def tcp_acceptor(server):
    while True:
        try:
            sock, _ = server.accept()
        except OSError:
            return
        start_thread(handle_connection, sock)


def handle_connection(sock):
    """Header đầu tiên quyết định kết nối là chat hay file."""
    try:
        sock.settimeout(10)
        reader = sock.makefile("rb")
        parts = (read_line(reader) or "").split("|", 3)

        if len(parts) == 2 and parts[0] == "CHAT" and parts[1]:
            name = parts[1]
            sock.settimeout(None)
            with lock:
                conns[name] = sock
            receive_messages(name, sock, reader)
        elif len(parts) == 4 and parts[0] == "FILE" and is_number(parts[2]):
            sender, size, filename = parts[1], int(parts[2]), parts[3]
            receive_file(sock, reader, sender, size, filename)
        else:
            close_socket(sock)
    except OSError:
        close_socket(sock)


def receive_messages(name, sock, reader):
    reason = "closed the chat"
    try:
        while True:
            header = read_line(reader)
            if header is None:
                break
            if header == "BYE":
                reason = "left the chat"
                break

            kind, _, length = header.partition("|")
            if kind != "MSG" or not is_number(length) or int(length) > MAX_MSG:
                break
            body = reader.read(int(length))
            if len(body) < int(length):
                break
            show_message(name, body.decode(errors="replace"))
    except OSError:
        reason = "disconnected"

    if remove_connection(name, sock):
        print(f"[*] {name} {reason}")


def remove_connection(name, sock):
    """Đóng kết nối chat; False nếu đã được gỡ trước đó."""
    global partner
    with lock:
        was_open = conns.get(name) is sock
        if was_open:
            del conns[name]
            if partner == name:
                partner = None
    close_socket(sock)
    return was_open


def show_message(name, text):
    line = f"[{name}] {text}"
    with lock:
        if name == partner:
            print(line)
        else:
            unread.setdefault(name, []).append(line)
            print(f"[*] New message from {name} ({len(unread[name])} unread)")


def send_message(text):
    with lock:
        name = partner
        sock = conns.get(name)
    if sock is None:
        print("[!] Chưa mở chat. Dùng /chat <tên|số>")
        return

    data = text.encode()
    if len(data) > MAX_MSG:
        print("[!] Tin nhắn quá dài (tối đa 1 MB)")
        return
    try:
        sock.sendall(f"MSG|{len(data)}\n".encode() + data)
    except OSError as error:
        remove_connection(name, sock)
        print(f"[!] Gửi cho {name} lỗi: {error}. Đã đóng chat.")
        return
    print(f"[{my_name}] {text}")


# --- TCP: truyền file (mỗi file một kết nối, một thread) ---
def human_size(size):
    for unit in ("B", "KB", "MB"):
        if size < 1024:
            return f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} GB"


def safe_filename(name):
    """Bỏ ký tự cấm và tên thiết bị của Windows."""
    name = re.sub(r'[\x00-\x1f<>:"/\\|?*]', "_", name).rstrip(". ")[:200] or "file"
    if re.fullmatch(r"(CON|PRN|AUX|NUL|COM\d|LPT\d)", name.split(".")[0], re.I):
        name = "_" + name
    return name


def send_file(name, peer, path):
    filename = safe_filename(os.path.basename(path))
    key = next(transfer_ids)
    try:
        size = os.path.getsize(path)
        print(f"[*] Sending {filename} ({human_size(size)}) to {name} ...")
        progress = [f"Send {filename}", 0, size]
        with lock:
            transfers[key] = progress

        with socket.create_connection((peer["ip"], peer["port"]), timeout=5) as sock:
            sock.settimeout(15)
            sock.sendall(f"FILE|{my_name}|{size}|{filename}\n".encode())
            with open(path, "rb") as file:
                sent = 0
                while sent < size:
                    chunk = file.read(min(CHUNK, size - sent))
                    if not chunk:
                        raise OSError("file bị thay đổi")
                    sock.sendall(chunk)
                    sent += len(chunk)
                    progress[1] = sent
            reply = read_line(sock.makefile("rb"))

        if reply == "OK":
            print(f"[*] Sent {filename} ... 100%  Done.")
        else:
            print(f"[!] {filename}: {name} chưa xác nhận")
    except OSError as error:
        print(f"[!] Sending {filename} failed: {error}")
    finally:
        with lock:
            transfers.pop(key, None)


def create_part_file(filename, sock):
    """Chọn tên chưa trùng và tạo sẵn file .part."""
    stem, extension = os.path.splitext(filename)
    with lock:
        path = os.path.join(download_dir, filename)
        number = 1
        while os.path.exists(path) or os.path.exists(path + ".part"):
            path = os.path.join(download_dir, f"{stem}_{number}{extension}")
            number += 1
        open(path + ".part", "wb").close()
        receiving[path + ".part"] = sock
    return path


def receive_file(sock, reader, sender, size, filename):
    filename = safe_filename(os.path.basename(filename.replace("\\", "/")))
    os.makedirs(download_dir, exist_ok=True)
    path = create_part_file(filename, sock)
    part = path + ".part"                 # đổi tên khi nhận đủ
    print(f"[*] Receiving {filename} ({human_size(size)}) from {sender} ...")
    key = next(transfer_ids)
    progress = [f"Recv {filename}", 0, size]
    with lock:
        transfers[key] = progress
    saved = False
    try:
        sock.settimeout(15)
        with open(part, "wb") as file:
            received = 0
            while received < size:
                chunk = reader.read1(min(CHUNK, size - received))
                if not chunk:
                    raise ConnectionError("mất kết nối")
                file.write(chunk)
                received += len(chunk)
                progress[1] = received
        os.replace(part, path)
        saved = True
        print(f"[*] Received {filename} ... 100%  Saved to {path}")
        sock.sendall(b"OK\n")
    except OSError as error:
        if not saved:
            print(f"[!] Receiving {filename} failed: {error}. Đã xoá file tạm.")
    finally:
        if not saved and os.path.exists(part):
            os.remove(part)
        with lock:
            transfers.pop(key, None)
            receiving.pop(part, None)
        close_socket(sock)


# --- Lệnh ---
def sorted_names():
    with lock:
        return sorted(peers, key=str.lower)


def find_name(text):
    """Tìm tên peer theo số thứ tự hoặc tên."""
    names = sorted_names()
    if is_number(text) and 1 <= int(text) <= len(names):
        return names[int(text) - 1]
    for name in names:
        if name.lower() == text.lower():
            return name
    return None


def command_list():
    with lock:
        names = sorted_names()
        if not names:
            print("[*] Không có peer online.")
        for number, name in enumerate(names, 1):
            print(f"  {number}. {name:<10} ({peers[name]['ip']})  {peers[name]['status']}")


def command_chat(text):
    global partner
    name = find_name(text)
    with lock:
        peer = peers.get(name)
        sock = conns.get(name)
    if peer is None:
        print("[!] Dùng: /chat <tên|số>")
        return
    if name == partner:
        print(f"[*] Đang chat với {name}.")
        return

    if sock is None:
        try:
            sock = socket.create_connection((peer["ip"], peer["port"]), timeout=3)
            sock.settimeout(None)
            sock.sendall(f"CHAT|{my_name}\n".encode())
        except OSError as error:
            print(f"[!] Không kết nối được tới {name}: {error}")
            return
        with lock:
            conns[name] = sock
        start_thread(receive_messages, name, sock, sock.makefile("rb"))
        print(f"[*] Connected to {name} ({peer['ip']}:{peer['port']})")
    else:
        print(f"[*] Switched to {name}")

    with lock:
        partner = name
        for line in unread.pop(name, []):
            print(line)


def command_leave():
    global partner
    with lock:
        name = partner
        partner = None
        sock = conns.pop(name, None)
    if sock is None:
        print("[*] Chưa mở chat.")
        return
    try:
        sock.sendall(b"BYE\n")
    except OSError:
        pass
    close_socket(sock)
    print(f"[*] Left chat with {name}")


def command_send(text):
    path = os.path.expanduser(text.strip("\"'"))
    with lock:
        name = partner
        peer = peers.get(name)
    if not text:
        print("[!] Dùng: /send <file>")
    elif name is None:
        print("[!] Chưa mở chat. Dùng /chat <tên|số>")
    elif peer is None:
        print(f"[!] {name} đang offline.")
    elif not os.path.isfile(path):
        print(f"[!] Không tìm thấy file: {text}")
    else:
        start_thread(send_file, name, peer, path)


def command_status(text):
    global my_status
    if text not in ("online", "away"):
        print("[!] Dùng: /status online | away")
        return
    my_status = text
    send_presence()                       # báo ngay, không chờ chu kỳ 3 s
    print(f"[*] Status: {my_status}")


def command_help():
    print("[*] /list | /chat <tên|số> | /leave | /send <file> | /status <online|away> | /quit\n"
          "    Nhập text và Enter để gửi.")


def run_line(line):
    command, _, argument = line.partition(" ")
    argument = argument.strip()

    if not line.startswith("/"):
        if line:
            send_message(line)
    elif command == "/list":
        command_list()
    elif command == "/chat":
        command_chat(argument)
    elif command == "/leave":
        command_leave()
    elif command == "/send":
        command_send(argument)
    elif command == "/status":
        command_status(argument)
    elif command == "/help":
        command_help()
    else:
        print("[!] Lệnh không hợp lệ. Gõ /help")


# --- Khởi động và thoát ---
def toolbar():
    """Thanh dưới cùng: partner, số tin chưa đọc, % truyền file."""
    with lock:
        total_unread = sum(len(lines) for lines in unread.values())
        items = [list(item) for item in transfers.values()]
    text = f" Chat: {partner or '-'} | Unread: {total_unread}"
    for label, done, size in items:
        percent = done * 100 // size if size else 100
        text += f" | {label} {percent}%"
    return text


def shutdown(server):
    with lock:
        chats = list(conns.values())
        conns.clear()
    for sock in chats:
        try:
            sock.sendall(b"BYE\n")
        except OSError:
            pass
        close_socket(sock)
    close_socket(server)

    # Ngắt các file đang nhận để chúng tự xóa .part
    for sock in list(receiving.values()):
        close_socket(sock)
    for _ in range(40):                   # chờ tối đa 2 giây
        if not receiving:
            break
        time.sleep(0.05)


def main():
    global my_name, my_port, download_dir
    parser = argparse.ArgumentParser()
    parser.add_argument("--name", required=True, help="tên hiển thị")
    parser.add_argument("--port", type=int, default=5000, help="cổng TCP, mặc định 5000")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("--port phải nằm trong khoảng 1-65535")
    my_name = args.name.strip().replace("|", "") or "anon"
    my_port = args.port
    download_dir = os.path.join("downloads", re.sub(r"[^\w.-]", "_", my_name))

    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    if os.name != "nt":                   # cho phép bind lại cổng đang TIME_WAIT
        server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        server.bind(("", my_port))
    except OSError as error:
        print(f"[!] Không mở được cổng TCP {my_port}: {error}")
        return
    server.listen()

    start_thread(tcp_acceptor, server)
    start_thread(udp_listener)
    start_thread(udp_broadcaster)
    start_thread(remove_offline_peers)

    session = PromptSession("> ", erase_when_done=True,
                            bottom_toolbar=toolbar, refresh_interval=0.2)
    with patch_stdout():
        print(f"[*] {my_name} | Listening on TCP port {my_port} | "
              f"Broadcasting on UDP port {UDP_PORT}")
        if psutil is None:
            print("[!] Chưa cài psutil, danh sách giao diện mạng có thể không đầy đủ (pip install psutil)")
        while True:
            try:
                line = session.prompt().strip()
            except (EOFError, KeyboardInterrupt):
                break
            if line == "/quit":
                break
            run_line(line)
        shutdown(server)
        print("Bye.")


if __name__ == "__main__":
    main()
