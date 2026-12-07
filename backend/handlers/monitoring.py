import io
import json
import random
import socket
from flask import Blueprint, request, jsonify, send_file
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment
from db import get_db, ensure_kelas, resolve_kelas_list
from handlers.auth import require_role
from handlers.ujian import _hitung_penilaian_tp, kategori_nilai, get_soal_for_student

mon_bp = Blueprint("mon_bp", __name__, url_prefix="/api/admin")

_TOKEN_CHARS = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def _gen_unique_token(conn):
    for _ in range(100):
        tok = "".join(random.choice(_TOKEN_CHARS) for _ in range(6))
        if not conn.execute("SELECT 1 FROM paket_ujian WHERE UPPER(token_ujian) = ?", (tok,)).fetchone():
            return tok
    raise RuntimeError("Gagal membuat token ujian unik.")


def _gen_unique_kode_ujian(conn):
    count = conn.execute("SELECT COUNT(*) FROM paket_ujian").fetchone()[0] + 1
    for i in range(count, count + 500):
        kode = f"UJN-{i:03d}"
        if not conn.execute("SELECT 1 FROM paket_ujian WHERE UPPER(kode_ujian) = ?", (kode,)).fetchone():
            return kode
    return "UJN-" + "".join(random.choice(_TOKEN_CHARS) for _ in range(4))


def _resolve_sesi_hasil(conn, sesi_row, soal_cache=None):
    """Ambil hasil penilaian TP & skor final untuk satu sesi (fallback hitung ulang jika sesi lama/sedang mengerjakan)."""
    paket_id = sesi_row["paket_id"]
    stu_kelas = str(sesi_row["kelas"] or "").strip() if "kelas" in sesi_row.keys() else ""
    stored_rekap = []
    try:
        parsed = json.loads(sesi_row["rekap_tp_json"] or "[]")
        if isinstance(parsed, list):
            stored_rekap = parsed
    except Exception:
        stored_rekap = []

    if stored_rekap and sesi_row["status"] == "SELESAI" and float(sesi_row["skor_maksimal"] or 0) > 0:
        skor_akhir = round(float(sesi_row["skor_akhir"] or 0), 2)
        skor_maksimal = round(float(sesi_row["skor_maksimal"] or 0), 2)
        nilai_final = round(float(sesi_row["nilai_final"] or 0), 2)
        return {
            "skor_akhir": skor_akhir,
            "skor_maksimal": skor_maksimal,
            "nilai_final": nilai_final,
            "kategori_final": kategori_nilai(nilai_final),
            "rekap_tp": stored_rekap,
        }

    cache_key = (paket_id, stu_kelas.upper())
    if soal_cache is not None and cache_key in soal_cache:
        soal_rows = soal_cache[cache_key]
    else:
        soal_rows = get_soal_for_student(conn, paket_id, stu_kelas, with_kunci=True)
        if soal_cache is not None:
            soal_cache[cache_key] = soal_rows

    try:
        answers_map = json.loads(sesi_row["detail_jawaban_json"] or "{}")
    except Exception:
        answers_map = {}

    return _hitung_penilaian_tp(soal_rows, answers_map)


def _detect_lan_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"


@mon_bp.route("/health", methods=["GET"])
@require_role("ADMIN_GURU")
def health_check():
    with get_db() as conn:
        wal = conn.execute("PRAGMA journal_mode;").fetchone()[0]
        total_users = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        total_soal = conn.execute("SELECT COUNT(*) FROM bank_soal").fetchone()[0]
    lan_ip = _detect_lan_ip()
    return jsonify({
        "connected": True,
        "mode": f"SQLite Lokal ({wal.upper()}) • 100% OFFLINE",
        "lan_url": f"http://{lan_ip}:5000",
        "stats": {"users": total_users, "soal": total_soal},
    })


@mon_bp.route("/dashboard", methods=["GET"])
@require_role("ADMIN_GURU")
def get_dashboard():
    with get_db() as conn:
        paket = [dict(r) for r in conn.execute(
            """
            SELECT p.*,
                   (SELECT COUNT(*) FROM bank_soal b WHERE b.paket_id = p.id) AS jumlah_soal
            FROM paket_ujian p
            ORDER BY p.id DESC
            """
        ).fetchall()]
        sesi_rows = conn.execute(
            """
            SELECT s.id AS sesi_id, s.paket_id, p.judul_ujian, u.kode_unik, u.nama_lengkap AS nama_siswa, u.username_nisn AS nisn,
                   u.kelas, s.waktu_mulai, s.waktu_selesai, s.status, s.jumlah_pelanggaran,
                   s.skor_akhir, s.skor_maksimal, s.nilai_final, s.rekap_tp_json, s.detail_jawaban_json
            FROM sesi_ujian_siswa s
            JOIN users u ON u.id = s.user_id
            JOIN paket_ujian p ON p.id = s.paket_id
            ORDER BY s.id DESC
            """
        ).fetchall()
        soal_cache = {}
        monitoring = []
        for r in sesi_rows:
            hasil = _resolve_sesi_hasil(conn, r, soal_cache)
            monitoring.append({
                "sesi_id": r["sesi_id"],
                "paket_id": r["paket_id"],
                "judul_ujian": r["judul_ujian"],
                "kode_unik": r["kode_unik"],
                "nama_siswa": r["nama_siswa"],
                "nisn": r["nisn"],
                "kelas": r["kelas"],
                "waktu_mulai": r["waktu_mulai"],
                "waktu_selesai": r["waktu_selesai"],
                "status": r["status"],
                "jumlah_pelanggaran": r["jumlah_pelanggaran"],
                "skor_akhir": hasil["skor_akhir"],
                "skor_maksimal": hasil["skor_maksimal"],
                "nilai_final": hasil["nilai_final"],
                "kategori_final": hasil["kategori_final"],
            })
    return jsonify({"success": True, "paketList": paket, "monitoring": monitoring})


@mon_bp.route("/hasil/<int:sesi_id>", methods=["GET"])
@require_role("ADMIN_GURU")
def get_hasil_sesi_admin(sesi_id):
    with get_db() as conn:
        r = conn.execute(
            """
            SELECT s.*, u.kode_unik, u.nama_lengkap, u.username_nisn, u.kelas,
                   p.kode_ujian, p.judul_ujian, p.mapel
            FROM sesi_ujian_siswa s
            JOIN users u ON u.id = s.user_id
            JOIN paket_ujian p ON p.id = s.paket_id
            WHERE s.id = ?
            """,
            (sesi_id,),
        ).fetchone()
        if not r:
            return jsonify({"success": False, "message": "Sesi ujian tidak ditemukan."}), 404
        hasil = _resolve_sesi_hasil(conn, r)

    return jsonify({
        "success": True,
        "hasil": {
            "sesi_id": r["id"],
            "paket_id": r["paket_id"],
            "siswa": {
                "kode_unik": r["kode_unik"] or "",
                "nama_lengkap": r["nama_lengkap"],
                "nisn": r["username_nisn"],
                "kelas": r["kelas"],
            },
            "paket": {
                "kode_ujian": r["kode_ujian"],
                "judul_ujian": r["judul_ujian"],
                "mapel": r["mapel"],
            },
            "waktu_mulai": r["waktu_mulai"],
            "waktu_selesai": r["waktu_selesai"],
            "jumlah_pelanggaran": r["jumlah_pelanggaran"],
            "status": r["status"],
            **hasil,
        },
    })


def _build_penilaian_tp_data(conn, paket_id_param=None, kelas_filter=""):
    paket_list = [dict(r) for r in conn.execute("SELECT * FROM paket_ujian ORDER BY id DESC").fetchall()]
    kelas_list = [r["nama_kelas"] for r in conn.execute("SELECT nama_kelas FROM kelas ORDER BY nama_kelas ASC").fetchall()]

    if not paket_list:
        return {
            "paketList": [],
            "kelasList": kelas_list,
            "selectedPaket": None,
            "tpColumns": [],
            "rows": [],
            "ringkasan": {"total_peserta": 0, "selesai": 0, "rata_rata_final": 0.0, "nilai_tertinggi": 0.0, "nilai_terendah": 0.0},
        }

    selected_paket = next((p for p in paket_list if str(p["id"]) == str(paket_id_param)), paket_list[0])
    pid = selected_paket["id"]

    # Ambil daftar TP dari soal di paket terpilih (urut id soal) + sinkron master TP
    soal_rows = conn.execute(
        """
        SELECT id, tipe_soal, kunci_json, bobot_skor, ruang_lingkup, tujuan_pembelajaran
        FROM bank_soal
        WHERE paket_id = ?
        ORDER BY id ASC
        """,
        (pid,),
    ).fetchall()

    tp_meta = {}
    for s in soal_rows:
        rl = str(s["ruang_lingkup"] or "").strip() or "Materi Umum"
        tp = str(s["tujuan_pembelajaran"] or "").strip() or (str(s["ruang_lingkup"] or "").strip() or "Tujuan Pembelajaran Umum")
        key = f"{rl.upper()} || {tp.upper()}"
        if key not in tp_meta:
            tp_meta[key] = {
                "key": key,
                "ruang_lingkup": rl,
                "tujuan_pembelajaran": tp,
                "jumlah_soal": 0,
                "skor_maksimal": 0.0,
                "nilai_list": [],
            }
        tp_meta[key]["jumlah_soal"] += 1
        tp_meta[key]["skor_maksimal"] = round(tp_meta[key]["skor_maksimal"] + float(s["bobot_skor"]), 2)

    sql = """
        SELECT s.*, u.kode_unik, u.nama_lengkap AS nama_siswa, u.username_nisn AS nisn, u.kelas
        FROM sesi_ujian_siswa s
        JOIN users u ON u.id = s.user_id
        WHERE s.paket_id = ?
    """
    params = [pid]
    if kelas_filter and kelas_filter.upper() != "SEMUA":
        sql += " AND UPPER(TRIM(u.kelas)) = UPPER(TRIM(?))"
        params.append(kelas_filter)
    sql += " ORDER BY u.kelas ASC, u.nama_lengkap ASC, u.kode_unik ASC"

    sesi_rows = conn.execute(sql, params).fetchall()
    soal_cache = {}
    rows = []
    final_scores = []
    selesai_count = 0

    for r in sesi_rows:
        hasil = _resolve_sesi_hasil(conn, r, soal_cache)
        tp_map = {}
        for item in hasil["rekap_tp"]:
            key = f"{item['ruang_lingkup'].upper()} || {item['tujuan_pembelajaran'].upper()}"
            tp_map[key] = item
            if key not in tp_meta:
                tp_meta[key] = {
                    "key": key,
                    "ruang_lingkup": item["ruang_lingkup"],
                    "tujuan_pembelajaran": item["tujuan_pembelajaran"],
                    "jumlah_soal": item["jumlah_soal"],
                    "skor_maksimal": item["skor_maksimal"],
                    "nilai_list": [],
                }
            tp_meta[key]["nilai_list"].append(item["nilai_tp"])

        if r["status"] == "SELESAI":
            selesai_count += 1
        final_scores.append(hasil["nilai_final"])

        rows.append({
            "sesi_id": r["id"],
            "kode_unik": r["kode_unik"] or "-",
            "nama_siswa": r["nama_siswa"],
            "nisn": r["nisn"],
            "kelas": r["kelas"],
            "status": r["status"],
            "jumlah_pelanggaran": r["jumlah_pelanggaran"],
            "waktu_selesai": r["waktu_selesai"],
            "skor_akhir": hasil["skor_akhir"],
            "skor_maksimal": hasil["skor_maksimal"],
            "nilai_final": hasil["nilai_final"],
            "kategori_final": hasil["kategori_final"],
            "rekap_tp": hasil["rekap_tp"],
            "tp_map": tp_map,
        })

    tp_columns = []
    for idx, meta in enumerate(tp_meta.values(), start=1):
        avg_tp = round(sum(meta["nilai_list"]) / len(meta["nilai_list"]), 2) if meta["nilai_list"] else 0.0
        tp_columns.append({
            "kode_kolom": f"TP {idx}",
            "key": meta["key"],
            "ruang_lingkup": meta["ruang_lingkup"],
            "tujuan_pembelajaran": meta["tujuan_pembelajaran"],
            "jumlah_soal": meta["jumlah_soal"],
            "skor_maksimal": meta["skor_maksimal"],
            "rata_rata": avg_tp,
        })

    ringkasan = {
        "total_peserta": len(rows),
        "selesai": selesai_count,
        "rata_rata_final": round(sum(final_scores) / len(final_scores), 2) if final_scores else 0.0,
        "nilai_tertinggi": round(max(final_scores), 2) if final_scores else 0.0,
        "nilai_terendah": round(min(final_scores), 2) if final_scores else 0.0,
    }

    return {
        "paketList": paket_list,
        "kelasList": kelas_list,
        "selectedPaket": selected_paket,
        "tpColumns": tp_columns,
        "rows": rows,
        "ringkasan": ringkasan,
    }


@mon_bp.route("/penilaian-tp", methods=["GET"])
@require_role("ADMIN_GURU")
def get_penilaian_tp():
    paket_id = request.args.get("paket_id", "").strip()
    kelas = request.args.get("kelas", "").strip()
    with get_db() as conn:
        data = _build_penilaian_tp_data(conn, paket_id, kelas)
    return jsonify({"success": True, **data})


@mon_bp.route("/paket", methods=["POST"])
@require_role("ADMIN_GURU")
def tambah_paket():
    data = request.get_json(silent=True) or {}
    judul = str(data.get("judul_ujian", "")).strip()
    mapel = str(data.get("mapel", "")).strip()
    kelas_input = data.get("kelas_list") if isinstance(data.get("kelas_list"), list) else data.get("kelas_target", "")
    try:
        durasi = max(5, int(data.get("durasi_menit", 60)))
    except Exception:
        durasi = 60
    acak = 1 if data.get("acak_soal", True) else 0

    if not judul or not mapel:
        return jsonify({"success": False, "message": "Judul ujian dan mata pelajaran wajib diisi."}), 400
    if not kelas_input or str(kelas_input).strip() == "-":
        return jsonify({"success": False, "message": "Pilih minimal 1 kelas target (misal VIA, VIB, atau SEMUA)."}), 400

    with get_db() as conn:
        kelas_final, kode_kelas_final = resolve_kelas_list(conn, kelas_input)
        kode_ujian = _gen_unique_kode_ujian(conn)
        token_ujian = _gen_unique_token(conn)
        cur = conn.execute(
            """
            INSERT INTO paket_ujian (kode_ujian, judul_ujian, mapel, kelas_target, kode_kelas, durasi_menit, token_ujian, status_ujian, acak_soal)
            VALUES (?, ?, ?, ?, ?, ?, ?, 'AKTIF', ?)
            """,
            (kode_ujian, judul, mapel, kelas_final, kode_kelas_final, durasi, token_ujian, acak),
        )
        conn.commit()
        paket_id = cur.lastrowid

    return jsonify({
        "success": True,
        "paket": {
            "id": paket_id,
            "kode_ujian": kode_ujian,
            "judul_ujian": judul,
            "mapel": mapel,
            "kelas_target": kelas_final,
            "kode_kelas": kode_kelas_final,
            "durasi_menit": durasi,
            "token_ujian": token_ujian,
            "status_ujian": "AKTIF",
            "acak_soal": acak,
            "jumlah_soal": 0,
        },
    })


@mon_bp.route("/paket/<int:paket_id>", methods=["PUT"])
@require_role("ADMIN_GURU")
def update_paket(paket_id):
    data = request.get_json(silent=True) or {}
    judul = str(data.get("judul_ujian", "")).strip()
    mapel = str(data.get("mapel", "")).strip()
    kelas_input = data.get("kelas_list") if isinstance(data.get("kelas_list"), list) else data.get("kelas_target", "")
    update_soal_kelas = bool(data.get("update_soal_kelas", True))
    try:
        durasi = max(5, int(data.get("durasi_menit", 60)))
    except Exception:
        durasi = 60
    acak = 1 if data.get("acak_soal", True) else 0

    if not judul or not mapel:
        return jsonify({"success": False, "message": "Judul ujian dan mata pelajaran wajib diisi."}), 400
    if not kelas_input or str(kelas_input).strip() == "-":
        return jsonify({"success": False, "message": "Pilih minimal 1 kelas target."}), 400

    with get_db() as conn:
        existing = conn.execute("SELECT id FROM paket_ujian WHERE id = ?", (paket_id,)).fetchone()
        if not existing:
            return jsonify({"success": False, "message": "Paket ujian tidak ditemukan."}), 404

        kelas_final, kode_kelas_final = resolve_kelas_list(conn, kelas_input)
        conn.execute(
            """
            UPDATE paket_ujian
            SET judul_ujian = ?, mapel = ?, kelas_target = ?, kode_kelas = ?, durasi_menit = ?, acak_soal = ?
            WHERE id = ?
            """,
            (judul, mapel, kelas_final, kode_kelas_final, durasi, acak, paket_id),
        )
        updated_soal = 0
        if update_soal_kelas:
            soal_kls = "" if kelas_final == "SEMUA" else kelas_final
            cur = conn.execute(
                "UPDATE bank_soal SET kelas = ?, kode_kelas = ? WHERE paket_id = ?",
                (soal_kls, kode_kelas_final, paket_id),
            )
            updated_soal = cur.rowcount
        conn.commit()

    return jsonify({
        "success": True,
        "updated_soal": updated_soal,
        "paket": {
            "id": paket_id,
            "judul_ujian": judul,
            "mapel": mapel,
            "kelas_target": kelas_final,
            "kode_kelas": kode_kelas_final,
            "durasi_menit": durasi,
            "acak_soal": acak,
        },
    })


@mon_bp.route("/paket/<int:paket_id>", methods=["DELETE"])
@require_role("ADMIN_GURU")
def hapus_paket(paket_id):
    with get_db() as conn:
        sesi_ids = [r["id"] for r in conn.execute("SELECT id FROM sesi_ujian_siswa WHERE paket_id = ?", (paket_id,)).fetchall()]
        for sid in sesi_ids:
            conn.execute("DELETE FROM sessions WHERE sesi_ujian_id = ?", (sid,))
        cur = conn.execute("DELETE FROM paket_ujian WHERE id = ?", (paket_id,))
        conn.commit()
        if cur.rowcount == 0:
            return jsonify({"success": False, "message": "Paket ujian tidak ditemukan."}), 404
    return jsonify({"success": True})


@mon_bp.route("/paket/<int:paket_id>/token", methods=["POST"])
@require_role("ADMIN_GURU")
def regenerate_token(paket_id):
    with get_db() as conn:
        new_token = _gen_unique_token(conn)
        conn.execute("UPDATE paket_ujian SET token_ujian = ? WHERE id = ?", (new_token, paket_id))
        conn.commit()
    return jsonify({"success": True, "token": new_token})


@mon_bp.route("/paket/<int:paket_id>/status", methods=["POST"])
@require_role("ADMIN_GURU")
def toggle_paket(paket_id):
    status_baru = str((request.get_json(silent=True) or {}).get("status", "AKTIF")).strip().upper()
    if status_baru not in ("AKTIF", "NONAKTIF"):
        return jsonify({"success": False, "message": "Status harus AKTIF atau NONAKTIF."}), 400
    with get_db() as conn:
        conn.execute("UPDATE paket_ujian SET status_ujian = ? WHERE id = ?", (status_baru, paket_id))
        conn.commit()
    return jsonify({"success": True})


@mon_bp.route("/sesi/<int:sesi_id>/unlock", methods=["POST"])
@require_role("ADMIN_GURU")
def unlock_siswa(sesi_id):
    with get_db() as conn:
        conn.execute("UPDATE sesi_ujian_siswa SET status = 'MENGERJAKAN', jumlah_pelanggaran = 0 WHERE id = ?", (sesi_id,))
        conn.commit()
    return jsonify({"success": True})


@mon_bp.route("/sesi/<int:sesi_id>/reset", methods=["DELETE"])
@require_role("ADMIN_GURU")
def reset_siswa(sesi_id):
    with get_db() as conn:
        conn.execute("DELETE FROM sessions WHERE sesi_ujian_id = ?", (sesi_id,))
        conn.execute("DELETE FROM sesi_ujian_siswa WHERE id = ?", (sesi_id,))
        conn.commit()
    return jsonify({"success": True})


@mon_bp.route("/export-nilai", methods=["GET"])
@require_role("ADMIN_GURU")
def export_nilai_excel():
    with get_db() as conn:
        sesi_rows = conn.execute(
            """
            SELECT s.*, u.kode_unik, u.username_nisn, u.nama_lengkap, u.kelas, p.judul_ujian
            FROM sesi_ujian_siswa s
            JOIN users u ON u.id = s.user_id
            JOIN paket_ujian p ON p.id = s.paket_id
            ORDER BY u.kelas ASC, u.nama_lengkap ASC, u.kode_unik ASC
            """
        ).fetchall()
        soal_cache = {}
        rekap_rows = []
        tp_detail_rows = []
        for r in sesi_rows:
            hasil = _resolve_sesi_hasil(conn, r, soal_cache)
            rekap_rows.append([
                r["kode_unik"] or "-",
                r["username_nisn"],
                r["nama_lengkap"],
                r["kelas"],
                r["judul_ujian"],
                r["status"],
                r["jumlah_pelanggaran"],
                hasil["skor_akhir"],
                hasil["skor_maksimal"],
                hasil["nilai_final"],
                hasil["kategori_final"],
                r["waktu_selesai"] or "",
            ])
            for tp in hasil["rekap_tp"]:
                tp_detail_rows.append([
                    r["kode_unik"] or "-",
                    r["nama_lengkap"],
                    r["kelas"],
                    r["judul_ujian"],
                    tp["ruang_lingkup"],
                    tp["tujuan_pembelajaran"],
                    tp["jumlah_soal"],
                    tp["skor_diperoleh"],
                    tp["skor_maksimal"],
                    tp["nilai_tp"],
                    tp["kategori"],
                ])

    wb = Workbook()
    ws = wb.active
    ws.title = "Rekap_Nilai"
    headers = [
        "Kode Unik", "NISN / Username", "Nama Siswa", "Kelas", "Paket Ujian",
        "Status", "Pelanggaran", "Skor Diperoleh", "Skor Maksimal",
        "Skor Final (0-100)", "Kategori", "Waktu Selesai",
    ]
    ws.append(headers)
    for col in range(1, len(headers) + 1):
        c = ws.cell(1, col)
        c.fill = PatternFill("solid", fgColor="065F46")
        c.font = Font(color="FFFFFF", bold=True)
    for r in rekap_rows:
        ws.append(r)

    widths = [18, 20, 28, 14, 30, 14, 13, 15, 15, 18, 16, 24]
    for i, w in enumerate(widths, start=1):
        ws.column_dimensions[ws.cell(1, i).column_letter].width = w
    ws.freeze_panes = "A2"

    # Sheet 2: Rincian Nilai per TP
    ws_tp = wb.create_sheet("Rekap_Per_TP")
    tp_headers = [
        "Kode Unik", "Nama Siswa", "Kelas", "Paket Ujian",
        "Ruang Lingkup Materi", "Tujuan Pembelajaran (TP)",
        "Jumlah Soal", "Skor TP", "Skor Maks TP", "Nilai TP (%)", "Kategori",
    ]
    ws_tp.append(tp_headers)
    for col in range(1, len(tp_headers) + 1):
        c = ws_tp.cell(1, col)
        c.fill = PatternFill("solid", fgColor="1E3A8A")
        c.font = Font(color="FFFFFF", bold=True)
    for r in tp_detail_rows:
        ws_tp.append(r)
    tp_widths = [18, 26, 14, 28, 24, 44, 12, 12, 13, 14, 16]
    for i, w in enumerate(tp_widths, start=1):
        ws_tp.column_dimensions[ws_tp.cell(1, i).column_letter].width = w
    ws_tp.freeze_panes = "A2"

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return send_file(buf, as_attachment=True, download_name="Rekap_Nilai_CBT_Offline.xlsx",
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@mon_bp.route("/export-nilai-tp", methods=["GET"])
@require_role("ADMIN_GURU")
def export_nilai_tp_matrix():
    paket_id = request.args.get("paket_id", "").strip()
    kelas = request.args.get("kelas", "").strip()
    with get_db() as conn:
        data = _build_penilaian_tp_data(conn, paket_id, kelas)

    wb = Workbook()
    ws = wb.active
    ws.title = "Penilaian_Per_TP"

    tp_cols = data["tpColumns"]
    headers = ["Kode Unik", "NISN / Username", "Nama Siswa", "Kelas", "Status"]
    headers += [f"{c['kode_kolom']}: {c['ruang_lingkup']}" for c in tp_cols]
    headers += ["Skor Diperoleh", "Skor Maksimal", "Skor Final (0-100)", "Kategori"]
    ws.append(headers)

    hdr_fill = PatternFill("solid", fgColor="1E3A8A")
    tp_fill = PatternFill("solid", fgColor="0F766E")
    final_fill = PatternFill("solid", fgColor="065F46")
    hdr_font = Font(color="FFFFFF", bold=True)
    for col in range(1, len(headers) + 1):
        c = ws.cell(1, col)
        if 6 <= col < 6 + len(tp_cols):
            c.fill = tp_fill
        elif col >= 6 + len(tp_cols):
            c.fill = final_fill
        else:
            c.fill = hdr_fill
        c.font = hdr_font
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)

    for row in data["rows"]:
        line = [row["kode_unik"], row["nisn"], row["nama_siswa"], row["kelas"], row["status"]]
        for c in tp_cols:
            tp_item = row["tp_map"].get(c["key"])
            line.append(tp_item["nilai_tp"] if tp_item else 0.0)
        line += [row["skor_akhir"], row["skor_maksimal"], row["nilai_final"], row["kategori_final"]]
        ws.append(line)

    ws.freeze_panes = "A2"
    for i in range(1, len(headers) + 1):
        ws.column_dimensions[ws.cell(1, i).column_letter].width = 22 if i >= 6 else (28 if i == 3 else 16)

    # Sheet 2: Keterangan & Rata-rata per TP
    ws_ring = wb.create_sheet("Keterangan_TP")
    ws_ring.append(["Kode Kolom", "Ruang Lingkup Materi", "Tujuan Pembelajaran (TP)", "Jumlah Soal", "Skor Maksimal", "Rata-rata Kelas (%)"])
    for col in range(1, 7):
        c = ws_ring.cell(1, col)
        c.fill = tp_fill
        c.font = hdr_font
    for c in tp_cols:
        ws_ring.append([c["kode_kolom"], c["ruang_lingkup"], c["tujuan_pembelajaran"], c["jumlah_soal"], c["skor_maksimal"], c["rata_rata"]])
    for i, w in enumerate([14, 28, 52, 13, 15, 20], start=1):
        ws_ring.column_dimensions[ws_ring.cell(1, i).column_letter].width = w
    ws_ring.freeze_panes = "A2"

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return send_file(
        buf,
        as_attachment=True,
        download_name="Rekap_Penilaian_Per_TP_CBT.xlsx",
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )