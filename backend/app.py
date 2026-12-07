import os
import socket
from flask import Flask, send_from_directory, redirect, jsonify, request
from db import init_db, BASE_DIR, UPLOAD_DIR
from handlers.auth import auth_bp
from handlers.soal_excel import soal_bp
from handlers.ujian import ujian_bp
from handlers.monitoring import mon_bp
from handlers.siswa import siswa_bp

FRONTEND_DIR = os.path.join(BASE_DIR, "frontend")

app = Flask(__name__, static_folder=FRONTEND_DIR, static_url_path="")
app.config["MAX_CONTENT_LENGTH"] = 50 * 1024 * 1024  # Maks 50MB untuk upload massal gambar

# Inisialisasi SQLite WAL & Seed Data Awal
init_db()

# Registrasi Blueprints API
app.register_blueprint(auth_bp)
app.register_blueprint(soal_bp)
app.register_blueprint(ujian_bp)
app.register_blueprint(mon_bp)
app.register_blueprint(siswa_bp)


@app.route("/")
def index():
    return redirect("/login.html")


@app.route("/uploads/soal_images/<path:filename>")
def serve_uploaded_image(filename):
    return send_from_directory(UPLOAD_DIR, filename)


def get_local_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"


def get_all_lan_ips():
    """Deteksi IP utama + seluruh IPv4 lokal aktif secara real-time (otomatis berubah saat pindah Wi-Fi/Hotspot)."""
    ips = []
    primary = get_local_ip()
    if primary and primary != "127.0.0.1":
        ips.append(primary)
    try:
        hostname = socket.gethostname()
        for info in socket.getaddrinfo(hostname, None, socket.AF_INET):
            ip = info[4][0]
            if ip and not ip.startswith("127.") and not ip.startswith("169.254.") and ip not in ips:
                ips.append(ip)
    except Exception:
        pass
    if not ips:
        ips.append("127.0.0.1")
    return ips


@app.route("/api/network-info", methods=["GET"])
def network_info():
    port = request.host.split(":")[1] if ":" in request.host else "5000"
    ips = get_all_lan_ips()
    urls = [f"http://{ip}:{port}" for ip in ips]
    return jsonify({
        "success": True,
        "hostname": socket.gethostname(),
        "primary_ip": ips[0],
        "primary_url": urls[0],
        "localhost_url": f"http://localhost:{port}",
        "all_urls": urls,
    })


if __name__ == "__main__":
    local_ip = get_local_ip()
    print("=" * 62)
    print("  CBT UJIAN SEKOLAH — SERVER 100% OFFLINE SIAP DIGUNAKAN")
    print("=" * 62)
    print(f"  Akses di komputer ini : http://localhost:5000")
    print(f"  Akses dari HP/Chromebook Siswa (1 jaringan Wi-Fi/LAN):")
    print(f"  >>>  http://{local_ip}:5000  <<<")
    print("=" * 62)
    try:
        from waitress import serve
        print("  Engine Server : Waitress Production WSGI (32 Threads, Maks 200 Koneksi)")
        print("=" * 62)
        serve(app, host="0.0.0.0", port=5000, threads=32, connection_limit=200, backlog=2048)
    except ImportError:
        print("  Engine Server : Flask Threaded (Fallback)")
        print("=" * 62)
        app.run(host="0.0.0.0", port=5000, threaded=True, debug=False)
