import io
import sqlite3
from flask import Blueprint, request, jsonify, send_file
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill, Alignment
from db import get_db, generate_kode_unik, generate_kode_kelas, ensure_kelas, soal_matches_kelas
from handlers.auth import require_role

siswa_bp = Blueprint("siswa_bp", __name__, url_prefix="/api/siswa")


def _ensure_kelas(conn, nama_kelas):
    """Pastikan kelas ada di tabel kelas (dengan kode_kelas unik) dan kembalikan nama kanoniknya."""
    nama, _ = ensure_kelas(conn, nama_kelas)
    return nama


@siswa_bp.route("/kelas", methods=["GET"])
@require_role("ADMIN_GURU")
def list_kelas():
    with get_db() as conn:
        rows = conn.execute(
            """
            SELECT k.id, k.kode_kelas, k.nama_kelas,
                   (SELECT COUNT(*) FROM users u WHERE u.role = 'SISWA' AND UPPER(TRIM(u.kelas)) = UPPER(TRIM(k.nama_kelas))) AS jumlah_siswa
            FROM kelas k
            ORDER BY k.nama_kelas ASC
            """
        ).fetchall()
        soal_tags = conn.execute("SELECT kelas, kode_kelas FROM bank_soal").fetchall()

    result = []
    for r in rows:
        item = dict(r)
        item["jumlah_soal"] = sum(
            1 for s in soal_tags
            if soal_matches_kelas(s["kelas"], s["kode_kelas"], item["nama_kelas"], item["kode_kelas"], allow_universal=False)
        )
        result.append(item)
    return jsonify({"success": True, "kelasList": result})


@siswa_bp.route("/kelas", methods=["POST"])
@require_role("ADMIN_GURU")
def tambah_kelas():
    data = request.get_json(silent=True) or {}
    nama_kelas = str(data.get("nama_kelas", "")).strip()
    if not nama_kelas:
        return jsonify({"success": False, "message": "Nama kelas wajib diisi."}), 400
    if nama_kelas == "-" or nama_kelas.upper() == "SEMUA":
        return jsonify({"success": False, "message": "Nama kelas tidak valid."}), 400

    with get_db() as conn:
        dup = conn.execute(
            "SELECT id FROM kelas WHERE UPPER(nama_kelas) = UPPER(?)",
            (nama_kelas,),
        ).fetchone()
        if dup:
            return jsonify({"success": False, "message": f"Kelas '{nama_kelas}' sudah terdaftar."}), 400
        kode_kelas = generate_kode_kelas(conn)
        cur = conn.execute("INSERT INTO kelas (kode_kelas, nama_kelas) VALUES (?, ?)", (kode_kelas, nama_kelas))
        conn.commit()
        kelas_id = cur.lastrowid

    return jsonify({
        "success": True,
        "kelas": {"id": kelas_id, "kode_kelas": kode_kelas, "nama_kelas": nama_kelas, "jumlah_siswa": 0, "jumlah_soal": 0},
    })


@siswa_bp.route("/kelas/<int:kelas_id>", methods=["DELETE"])
@require_role("ADMIN_GURU")
def hapus_kelas(kelas_id):
    with get_db() as conn:
        row = conn.execute("SELECT id, nama_kelas FROM kelas WHERE id = ?", (kelas_id,)).fetchone()
        if not row:
            return jsonify({"success": False, "message": "Kelas tidak ditemukan."}), 404
        count = conn.execute(
            "SELECT COUNT(*) FROM users WHERE role = 'SISWA' AND UPPER(TRIM(kelas)) = UPPER(TRIM(?))",
            (row["nama_kelas"],),
        ).fetchone()[0]
        if count > 0:
            return jsonify({
                "success": False,
                "message": f"Kelas '{row['nama_kelas']}' tidak bisa dihapus karena masih memiliki {count} siswa.",
            }), 400
        conn.execute("DELETE FROM kelas WHERE id = ?", (kelas_id,))
        conn.commit()
    return jsonify({"success": True})


@siswa_bp.route("", methods=["GET"])
@require_role("ADMIN_GURU")
def list_siswa():
    kelas_filter = str(request.args.get("kelas", "")).strip()
    q = str(request.args.get("q", "")).strip()
    sort_mode = str(request.args.get("sort", "")).strip().lower()

    sql = """
        SELECT u.id, u.kode_unik, u.username_nisn, u.nama_lengkap, u.kelas, u.password,
               COALESCE(k.kode_kelas, '') AS kode_kelas,
               (SELECT COUNT(*) FROM sesi_ujian_siswa s WHERE s.user_id = u.id) AS total_sesi
        FROM users u
        LEFT JOIN kelas k ON UPPER(TRIM(k.nama_kelas)) = UPPER(TRIM(u.kelas))
        WHERE u.role = 'SISWA'
    """
    params = []
    if kelas_filter and kelas_filter.upper() != "SEMUA":
        sql += " AND (UPPER(TRIM(u.kelas)) = UPPER(TRIM(?)) OR UPPER(TRIM(COALESCE(k.kode_kelas, ''))) = UPPER(TRIM(?)))"
        params.extend([kelas_filter, kelas_filter])
    if q:
        like = f"%{q}%"
        sql += " AND (u.nama_lengkap LIKE ? OR u.kode_unik LIKE ? OR u.username_nisn LIKE ? OR u.kelas LIKE ?)"
        params.extend([like, like, like, like])
    if sort_mode == "kelas":
        sql += " ORDER BY u.kelas ASC, u.nama_lengkap ASC, u.kode_unik ASC"
    else:
        sql += " ORDER BY u.id DESC"

    with get_db() as conn:
        rows = conn.execute(sql, params).fetchall()
    return jsonify({"success": True, "siswaList": [dict(r) for r in rows]})


@siswa_bp.route("", methods=["POST"])
@require_role("ADMIN_GURU")
def tambah_siswa():
    data = request.get_json(silent=True) or {}
    nama_lengkap = str(data.get("nama_lengkap", "")).strip()
    kelas_raw = str(data.get("kelas", "")).strip()
    nisn_raw = str(data.get("username_nisn", "")).strip()
    password = str(data.get("password", "")).strip() or "123456"

    if not nama_lengkap:
        return jsonify({"success": False, "message": "Nama lengkap siswa wajib diisi."}), 400
    if not kelas_raw or kelas_raw == "-":
        return jsonify({"success": False, "message": "Kelas siswa wajib dipilih atau diisi."}), 400

    with get_db() as conn:
        kelas_final = _ensure_kelas(conn, kelas_raw)
        kode_unik = generate_kode_unik(conn)
        username_nisn = nisn_raw if nisn_raw else kode_unik

        dup = conn.execute(
            "SELECT id, nama_lengkap FROM users WHERE UPPER(username_nisn) = UPPER(?) OR UPPER(kode_unik) = UPPER(?)",
            (username_nisn, username_nisn),
        ).fetchone()
        if dup:
            return jsonify({
                "success": False,
                "message": f"NISN/Username '{username_nisn}' sudah digunakan oleh {dup['nama_lengkap']}.",
            }), 400

        try:
            cur = conn.execute(
                """
                INSERT INTO users (kode_unik, username_nisn, password, nama_lengkap, role, kelas)
                VALUES (?, ?, ?, ?, 'SISWA', ?)
                """,
                (kode_unik, username_nisn, password, nama_lengkap, kelas_final),
            )
            conn.commit()
            user_id = cur.lastrowid
        except sqlite3.IntegrityError as e:
            return jsonify({"success": False, "message": f"Data duplikat: {str(e)}"}), 400

    return jsonify({
        "success": True,
        "siswa": {
            "id": user_id,
            "kode_unik": kode_unik,
            "username_nisn": username_nisn,
            "nama_lengkap": nama_lengkap,
            "kelas": kelas_final,
            "password": password,
        },
    })


@siswa_bp.route("/<int:user_id>", methods=["PUT"])
@require_role("ADMIN_GURU")
def update_siswa(user_id):
    data = request.get_json(silent=True) or {}
    nama_lengkap = str(data.get("nama_lengkap", "")).strip()
    kelas_raw = str(data.get("kelas", "")).strip()
    nisn_raw = str(data.get("username_nisn", "")).strip()
    password_raw = str(data.get("password", "")).strip()

    if not nama_lengkap:
        return jsonify({"success": False, "message": "Nama lengkap siswa wajib diisi."}), 400
    if not kelas_raw or kelas_raw == "-":
        return jsonify({"success": False, "message": "Kelas siswa wajib diisi."}), 400

    with get_db() as conn:
        existing = conn.execute(
            "SELECT * FROM users WHERE id = ? AND role = 'SISWA'",
            (user_id,),
        ).fetchone()
        if not existing:
            return jsonify({"success": False, "message": "Data siswa tidak ditemukan."}), 404

        kelas_final = _ensure_kelas(conn, kelas_raw)
        username_nisn = nisn_raw if nisn_raw else (existing["kode_unik"] or existing["username_nisn"])
        password_final = password_raw if password_raw else existing["password"]

        dup = conn.execute(
            """
            SELECT id, nama_lengkap FROM users
            WHERE id != ? AND (UPPER(username_nisn) = UPPER(?) OR UPPER(kode_unik) = UPPER(?))
            """,
            (user_id, username_nisn, username_nisn),
        ).fetchone()
        if dup:
            return jsonify({
                "success": False,
                "message": f"NISN/Username '{username_nisn}' sudah digunakan oleh {dup['nama_lengkap']}.",
            }), 400

        conn.execute(
            """
            UPDATE users
            SET nama_lengkap = ?, kelas = ?, username_nisn = ?, password = ?
            WHERE id = ? AND role = 'SISWA'
            """,
            (nama_lengkap, kelas_final, username_nisn, password_final, user_id),
        )
        conn.commit()

    return jsonify({
        "success": True,
        "siswa": {
            "id": user_id,
            "kode_unik": existing["kode_unik"],
            "username_nisn": username_nisn,
            "nama_lengkap": nama_lengkap,
            "kelas": kelas_final,
            "password": password_final,
        },
    })


@siswa_bp.route("/<int:user_id>", methods=["DELETE"])
@require_role("ADMIN_GURU")
def hapus_siswa(user_id):
    with get_db() as conn:
        cur = conn.execute("DELETE FROM users WHERE id = ? AND role = 'SISWA'", (user_id,))
        conn.commit()
        if cur.rowcount == 0:
            return jsonify({"success": False, "message": "Data siswa tidak ditemukan."}), 404
    return jsonify({"success": True})


@siswa_bp.route("/template-excel", methods=["GET"])
def download_template_siswa():
    wb = Workbook()
    ws = wb.active
    ws.title = "Data_Siswa"

    headers = ["nama_lengkap", "kelas", "nisn_opsional", "password_opsional"]
    ws.append(headers)
    fill = PatternFill("solid", fgColor="1E3A8A")
    font = Font(color="FFFFFF", bold=True)
    for col in range(1, len(headers) + 1):
        c = ws.cell(row=1, column=col)
        c.fill = fill
        c.font = font
        c.alignment = Alignment(horizontal="center", vertical="center")

    samples = [
        ["Ahmad Fauzi", "XII IPA 1", "0091112233", "123456"],
        ["Ahmad Fauzi", "XII IPA 2", "", ""],
        ["Dewi Lestari", "XII IPS 1", "", "rahasia1"],
    ]
    for r in samples:
        ws.append(r)

    widths = [30, 18, 20, 20]
    for i, w in enumerate(widths, start=1):
        ws.column_dimensions[ws.cell(1, i).column_letter].width = w
    ws.freeze_panes = "A2"

    ws_g = wb.create_sheet("Petunjuk")
    guides = [
        ["PETUNJUK IMPOR DATA SISWA (CBT OFFLINE)"],
        ["1. Kolom wajib diisi: nama_lengkap dan kelas."],
        ["2. Sistem otomatis membuat KODE UNIK (contoh: SW-7K4M9X) untuk setiap siswa agar nilai tidak tertukar meski nama sama."],
        ["3. Kolom nisn_opsional boleh dikosongkan (jika kosong, username login siswa otomatis memakai Kode Unik)."],
        ["4. Kolom password_opsional boleh dikosongkan (default: 123456)."],
        ["5. Kelas baru pada Excel otomatis ditambahkan ke daftar kelas."],
    ]
    for g in guides:
        ws_g.append(g)
    ws_g.column_dimensions["A"].width = 105

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return send_file(
        buf,
        as_attachment=True,
        download_name="Template_Data_Siswa_CBT.xlsx",
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


@siswa_bp.route("/import-excel", methods=["POST"])
@require_role("ADMIN_GURU")
def import_siswa_excel():
    file = request.files.get("file")
    if not file or not file.filename.lower().endswith(".xlsx"):
        return jsonify({"success": False, "message": "Wajib mengunggah file Excel (.xlsx)."}), 400

    try:
        wb = load_workbook(io.BytesIO(file.read()), data_only=True)
    except Exception:
        return jsonify({"success": False, "message": "File Excel rusak atau format tidak valid. Gunakan template .xlsx resmi."}), 400
    ws = wb["Data_Siswa"] if "Data_Siswa" in wb.sheetnames else wb.active

    inserted = 0
    errors = []
    with get_db() as conn:
        for row_idx, row in enumerate(ws.iter_rows(min_row=2, values_only=True), start=2):
            vals = list(row) + [None] * max(0, 4 - len(row))
            if all(v is None or str(v).strip() == "" for v in vals[:4]):
                continue
            nama = str(vals[0] or "").strip()
            kelas_raw = str(vals[1] or "").strip()
            nisn_raw = str(vals[2] or "").strip()
            pass_raw = str(vals[3] or "").strip() or "123456"

            # Hilangkan .0 jika Excel menyimpan angka sebagai float
            if nisn_raw.endswith(".0") and nisn_raw[:-2].isdigit():
                nisn_raw = nisn_raw[:-2]
            if pass_raw.endswith(".0") and pass_raw[:-2].isdigit():
                pass_raw = pass_raw[:-2]

            if not nama:
                errors.append(f"Baris {row_idx}: Nama lengkap kosong.")
                continue
            if not kelas_raw or kelas_raw == "-":
                errors.append(f"Baris {row_idx}: Kelas kosong.")
                continue

            kelas_final = _ensure_kelas(conn, kelas_raw)
            kode_unik = generate_kode_unik(conn)
            username_nisn = nisn_raw if nisn_raw else kode_unik

            dup = conn.execute(
                "SELECT id FROM users WHERE UPPER(username_nisn) = UPPER(?) OR UPPER(kode_unik) = UPPER(?)",
                (username_nisn, username_nisn),
            ).fetchone()
            if dup:
                errors.append(f"Baris {row_idx}: NISN/Username '{username_nisn}' sudah terdaftar.")
                continue

            conn.execute(
                """
                INSERT INTO users (kode_unik, username_nisn, password, nama_lengkap, role, kelas)
                VALUES (?, ?, ?, ?, 'SISWA', ?)
                """,
                (kode_unik, username_nisn, pass_raw, nama, kelas_final),
            )
            inserted += 1
        conn.commit()

    return jsonify({
        "success": True,
        "inserted": inserted,
        "errors": errors,
        "message": f"{inserted} siswa berhasil diimpor dengan kode unik ({len(errors)} baris gagal).",
    })


@siswa_bp.route("/export-akun", methods=["GET"])
@require_role("ADMIN_GURU")
def export_akun_siswa():
    kelas_filter = str(request.args.get("kelas", "")).strip()
    sql = """
        SELECT kode_unik, nama_lengkap, kelas, username_nisn, password
        FROM users
        WHERE role = 'SISWA'
    """
    params = []
    if kelas_filter and kelas_filter.upper() != "SEMUA":
        sql += " AND UPPER(TRIM(kelas)) = UPPER(TRIM(?))"
        params.append(kelas_filter)
    sql += " ORDER BY kelas ASC, nama_lengkap ASC, kode_unik ASC"

    with get_db() as conn:
        rows = conn.execute(sql, params).fetchall()

    wb = Workbook()
    ws = wb.active
    ws.title = "Akun_Siswa"
    headers = ["Kode Unik Siswa", "Nama Lengkap", "Kelas", "NISN / Username", "Password"]
    ws.append(headers)
    for col in range(1, len(headers) + 1):
        c = ws.cell(1, col)
        c.fill = PatternFill("solid", fgColor="1E3A8A")
        c.font = Font(color="FFFFFF", bold=True)
        c.alignment = Alignment(horizontal="center", vertical="center")
    for r in rows:
        ws.append(list(r))

    widths = [20, 30, 16, 22, 16]
    for i, w in enumerate(widths, start=1):
        ws.column_dimensions[ws.cell(1, i).column_letter].width = w
    ws.freeze_panes = "A2"

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return send_file(
        buf,
        as_attachment=True,
        download_name="Daftar_Akun_dan_Kode_Unik_Siswa.xlsx",
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
