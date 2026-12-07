import uuid
from datetime import datetime, timedelta
from functools import wraps
from flask import Blueprint, request, jsonify
from db import get_db

auth_bp = Blueprint("auth_bp", __name__, url_prefix="/api/auth")


def _extract_token():
    auth_header = request.headers.get("Authorization", "")
    if auth_header.startswith("Bearer "):
        return auth_header.replace("Bearer ", "", 1).strip()
    return request.args.get("token", "").strip()


def require_role(role_required):
    def decorator(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            token = _extract_token()
            if not token:
                return jsonify({"success": False, "message": "Token sesi tidak ditemukan. Silakan login ulang."}), 401
            with get_db() as conn:
                sess = conn.execute(
                    """
                    SELECT s.token, s.user_id, s.role, s.sesi_ujian_id, u.kode_unik, u.username_nisn, u.nama_lengkap, u.kelas
                    FROM sessions s
                    JOIN users u ON u.id = s.user_id
                    WHERE s.token = ?
                    """,
                    (token,),
                ).fetchone()
            if not sess or sess["role"] != role_required:
                return jsonify({"success": False, "message": "Akses ditolak atau sesi telah kedaluwarsa."}), 403
            request.current_user = dict(sess)
            return fn(*args, **kwargs)
        return wrapper
    return decorator


@auth_bp.route("/login-admin", methods=["POST"])
def login_admin():
    data = request.get_json(silent=True) or {}
    username = str(data.get("username", "")).strip()
    password = str(data.get("password", "")).strip()

    with get_db() as conn:
        user = conn.execute(
            "SELECT * FROM users WHERE username_nisn = ? AND password = ?",
            (username, password),
        ).fetchone()

        if not user:
            return jsonify({"success": False, "message": "Username atau Password salah."}), 401
        if user["role"] != "ADMIN_GURU":
            return jsonify({"success": False, "message": "Akses Ditolak: Akun Anda bukan akun Guru/Admin."}), 403

        token = "ADM_" + uuid.uuid4().hex
        conn.execute(
            "INSERT INTO sessions (token, user_id, role) VALUES (?, ?, ?)",
            (token, user["id"], "ADMIN_GURU"),
        )
        conn.commit()

    return jsonify({
        "success": True,
        "token": token,
        "user": {"id": user["id"], "nama_lengkap": user["nama_lengkap"], "role": user["role"]},
    })


@auth_bp.route("/login-siswa", methods=["POST"])
def login_siswa():
    data = request.get_json(silent=True) or {}
    nisn = str(data.get("nisn", "")).strip()
    password = str(data.get("password", "")).strip()
    token_ujian = str(data.get("token_ujian", "")).strip().upper()

    if not nisn or not password or len(token_ujian) != 6:
        return jsonify({"success": False, "message": "Kode Unik/NISN, Password, dan Token Ujian (6 karakter) wajib diisi."}), 400

    with get_db() as conn:
        user = conn.execute(
            "SELECT * FROM users WHERE (UPPER(kode_unik) = UPPER(?) OR UPPER(username_nisn) = UPPER(?)) AND password = ?",
            (nisn, nisn, password),
        ).fetchone()
        if not user:
            return jsonify({"success": False, "message": "Kode Unik/NISN atau Password salah."}), 401
        if user["role"] != "SISWA":
            return jsonify({"success": False, "message": "Akun ini bukan akun Siswa. Gunakan tab Guru/Admin."}), 403

        paket = conn.execute("SELECT * FROM paket_ujian WHERE UPPER(token_ujian) = ?", (token_ujian,)).fetchone()
        if not paket:
            return jsonify({"success": False, "message": "Token Ujian tidak ditemukan."}), 404
        if paket["status_ujian"] != "AKTIF":
            return jsonify({"success": False, "message": "Paket ujian sedang NONAKTIF."}), 403

        targets = [k.strip().upper() for k in str(paket["kelas_target"]).split(",") if k.strip()]
        paket_kode_list = [k.strip().upper() for k in str(paket["kode_kelas"] or "").split(",") if k.strip()]
        stu_kelas = str(user["kelas"] or "").strip()
        krow = conn.execute(
            "SELECT kode_kelas FROM kelas WHERE UPPER(TRIM(nama_kelas)) = UPPER(?)",
            (stu_kelas,),
        ).fetchone()
        stu_kode_kelas = str(krow["kode_kelas"] or "").strip().upper() if krow else ""

        allowed = (
            "SEMUA" in targets
            or stu_kelas.upper() in targets
            or (stu_kode_kelas and stu_kode_kelas in targets)
            or (stu_kode_kelas and stu_kode_kelas in paket_kode_list)
        )
        if not allowed:
            return jsonify({
                "success": False,
                "message": f"Kelas Anda ({stu_kelas}{f' / {stu_kode_kelas}' if stu_kode_kelas else ''}) tidak terdaftar di paket ujian untuk {paket['kelas_target']}.",
            }), 403

        sesi = conn.execute(
            "SELECT * FROM sesi_ujian_siswa WHERE paket_id = ? AND user_id = ?",
            (paket["id"], user["id"]),
        ).fetchone()

        if sesi:
            if sesi["status"] == "TERKUNCI":
                return jsonify({"success": False, "message": "Akun ujian Anda TERKUNCI akibat pelanggaran. Hubungi Pengawas."}), 403
            if sesi["status"] == "SELESAI":
                return jsonify({"success": False, "message": "Anda sudah menyelesaikan ujian ini."}), 403
            sesi_id = sesi["id"]
        else:
            now = datetime.now()
            batas = now + timedelta(minutes=int(paket["durasi_menit"]))
            cur = conn.execute(
                """
                INSERT INTO sesi_ujian_siswa (paket_id, user_id, waktu_mulai, waktu_batas, status, jumlah_pelanggaran, skor_akhir, detail_jawaban_json)
                VALUES (?, ?, ?, ?, 'MENGERJAKAN', 0, 0, '{}')
                """,
                (paket["id"], user["id"], now.isoformat(), batas.isoformat()),
            )
            sesi_id = cur.lastrowid

        stu_token = "STU_" + uuid.uuid4().hex
        conn.execute(
            "INSERT INTO sessions (token, user_id, role, sesi_ujian_id) VALUES (?, ?, 'SISWA', ?)",
            (stu_token, user["id"], sesi_id),
        )
        conn.commit()

    return jsonify({"success": True, "token": stu_token})


@auth_bp.route("/logout", methods=["POST"])
def logout():
    token = _extract_token()
    if token:
        with get_db() as conn:
            conn.execute("DELETE FROM sessions WHERE token = ?", (token,))
            conn.commit()
    return jsonify({"success": True})


@auth_bp.route("/me", methods=["GET"])
def me():
    token = _extract_token()
    if not token:
        return jsonify({"valid": False}), 401
    with get_db() as conn:
        sess = conn.execute(
            "SELECT s.role, u.kode_unik, u.nama_lengkap, u.username_nisn, u.kelas FROM sessions s JOIN users u ON u.id = s.user_id WHERE s.token = ?",
            (token,),
        ).fetchone()
    if not sess:
        return jsonify({"valid": False}), 401
    return jsonify({"valid": True, "user": dict(sess)})
