import io
import os
import re
import json
import time
from flask import Blueprint, request, jsonify, send_file
from werkzeug.utils import secure_filename
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill, Alignment
from db import get_db, UPLOAD_DIR, sync_tp, ensure_kelas, resolve_kelas_list, soal_matches_kelas
from handlers.auth import require_role

soal_bp = Blueprint("soal_bp", __name__, url_prefix="/api/soal")


@soal_bp.route("/tp/<int:paket_id>", methods=["GET"])
@require_role("ADMIN_GURU")
def list_tp_paket(paket_id):
    with get_db() as conn:
        rows = conn.execute(
            """
            SELECT t.id, t.paket_id, t.ruang_lingkup, t.tujuan_pembelajaran,
                   COUNT(b.id) AS jumlah_soal,
                   COALESCE(SUM(b.bobot_skor), 0) AS total_bobot
            FROM tujuan_pembelajaran t
            LEFT JOIN bank_soal b
              ON b.paket_id = t.paket_id
             AND UPPER(TRIM(COALESCE(b.ruang_lingkup, ''))) = UPPER(TRIM(t.ruang_lingkup))
             AND UPPER(TRIM(COALESCE(b.tujuan_pembelajaran, ''))) = UPPER(TRIM(t.tujuan_pembelajaran))
            WHERE t.paket_id = ?
            GROUP BY t.id
            ORDER BY t.id ASC
            """,
            (paket_id,),
        ).fetchall()
    return jsonify({"success": True, "tpList": [dict(r) for r in rows]})


@soal_bp.route("/tp/<int:paket_id>", methods=["POST"])
@require_role("ADMIN_GURU")
def tambah_tp_paket(paket_id):
    data = request.get_json(silent=True) or {}
    rl = str(data.get("ruang_lingkup", "")).strip()
    tp = str(data.get("tujuan_pembelajaran", "")).strip()
    if not rl and not tp:
        return jsonify({"success": False, "message": "Ruang Lingkup Materi atau Tujuan Pembelajaran wajib diisi."}), 400
    with get_db() as conn:
        rl_final, tp_final = sync_tp(conn, paket_id, rl, tp)
        conn.commit()
        row = conn.execute(
            """
            SELECT id, paket_id, ruang_lingkup, tujuan_pembelajaran
            FROM tujuan_pembelajaran
            WHERE paket_id = ? AND UPPER(ruang_lingkup) = UPPER(?) AND UPPER(tujuan_pembelajaran) = UPPER(?)
            """,
            (paket_id, rl_final, tp_final),
        ).fetchone()
    return jsonify({"success": True, "tp": dict(row)})


@soal_bp.route("/tp/<int:tp_id>", methods=["DELETE"])
@require_role("ADMIN_GURU")
def hapus_tp_paket(tp_id):
    with get_db() as conn:
        row = conn.execute("SELECT * FROM tujuan_pembelajaran WHERE id = ?", (tp_id,)).fetchone()
        if not row:
            return jsonify({"success": False, "message": "Data TP tidak ditemukan."}), 404
        used = conn.execute(
            """
            SELECT COUNT(*) FROM bank_soal
            WHERE paket_id = ?
              AND UPPER(TRIM(COALESCE(ruang_lingkup, ''))) = UPPER(TRIM(?))
              AND UPPER(TRIM(COALESCE(tujuan_pembelajaran, ''))) = UPPER(TRIM(?))
            """,
            (row["paket_id"], row["ruang_lingkup"], row["tujuan_pembelajaran"]),
        ).fetchone()[0]
        if used > 0:
            return jsonify({
                "success": False,
                "message": f"TP ini masih dipakai oleh {used} soal di paket ini.",
            }), 400
        conn.execute("DELETE FROM tujuan_pembelajaran WHERE id = ?", (tp_id,))
        conn.commit()
    return jsonify({"success": True})


@soal_bp.route("/list/<int:paket_id>", methods=["GET"])
@require_role("ADMIN_GURU")
def list_soal_paket(paket_id):
    kelas_filter = str(request.args.get("kelas", "")).strip()
    with get_db() as conn:
        rows = conn.execute(
            """
            SELECT id, tipe_soal, pertanyaan, bobot_skor, ruang_lingkup, tujuan_pembelajaran, kelas, kode_kelas
            FROM bank_soal
            WHERE paket_id = ?
            ORDER BY id DESC
            """,
            (paket_id,),
        ).fetchall()
        if kelas_filter and kelas_filter.upper() != "SEMUA":
            krow = conn.execute(
                "SELECT nama_kelas, kode_kelas FROM kelas WHERE UPPER(nama_kelas) = UPPER(?) OR UPPER(kode_kelas) = UPPER(?)",
                (kelas_filter, kelas_filter),
            ).fetchone()
            tk = krow["nama_kelas"] if krow else kelas_filter
            tkk = krow["kode_kelas"] if krow else kelas_filter
            rows = [r for r in rows if soal_matches_kelas(r["kelas"], r["kode_kelas"], tk, tkk, allow_universal=False)]
    return jsonify({"success": True, "soalList": [dict(r) for r in rows]})


@soal_bp.route("/<int:soal_id>/tp", methods=["PUT"])
@require_role("ADMIN_GURU")
def update_soal_tp(soal_id):
    data = request.get_json(silent=True) or {}
    rl_raw = str(data.get("ruang_lingkup", "")).strip()
    tp_raw = str(data.get("tujuan_pembelajaran", "")).strip()
    with get_db() as conn:
        row = conn.execute("SELECT id, paket_id FROM bank_soal WHERE id = ?", (soal_id,)).fetchone()
        if not row:
            return jsonify({"success": False, "message": "Soal tidak ditemukan."}), 404
        rl_final, tp_final = sync_tp(conn, row["paket_id"], rl_raw, tp_raw)
        conn.execute(
            "UPDATE bank_soal SET ruang_lingkup = ?, tujuan_pembelajaran = ? WHERE id = ?",
            (rl_final, tp_final, soal_id),
        )
        conn.commit()
    return jsonify({"success": True, "ruang_lingkup": rl_final, "tujuan_pembelajaran": tp_final})


@soal_bp.route("/<int:soal_id>", methods=["DELETE"])
@require_role("ADMIN_GURU")
def hapus_soal(soal_id):
    with get_db() as conn:
        cur = conn.execute("DELETE FROM bank_soal WHERE id = ?", (soal_id,))
        conn.commit()
        if cur.rowcount == 0:
            return jsonify({"success": False, "message": "Soal tidak ditemukan."}), 404
    return jsonify({"success": True})


def _delete_or_detach_kelas_from_soal(conn, rows, nama_k, kode_k):
    """Hapus soal jika hanya milik kelas tersebut; jika dipakai multi-kelas (misal VIA, VIB), lepaskan kelas target saja."""
    deleted = 0
    detached = 0
    tk_u = str(nama_k or "").strip().upper()
    tkk_u = str(kode_k or "").strip().upper()
    for r in rows:
        if not soal_matches_kelas(r["kelas"], r["kode_kelas"], nama_k, kode_k, allow_universal=False):
            continue
        k_items = [x.strip() for x in str(r["kelas"] or "").split(",") if x.strip()]
        kk_items = [x.strip() for x in str(r["kode_kelas"] or "").split(",") if x.strip()]
        rem_k = [x for x in k_items if x.upper() != tk_u]
        rem_kk = [x for x in kk_items if x.upper() != tkk_u]
        if not rem_k and not rem_kk:
            conn.execute("DELETE FROM bank_soal WHERE id = ?", (r["id"],))
            deleted += 1
        else:
            conn.execute(
                "UPDATE bank_soal SET kelas = ?, kode_kelas = ? WHERE id = ?",
                (", ".join(rem_k), ",".join(rem_kk), r["id"]),
            )
            detached += 1
    return deleted, detached


@soal_bp.route("/hapus-semua/paket/<int:paket_id>", methods=["DELETE"])
@require_role("ADMIN_GURU")
def hapus_semua_soal_paket(paket_id):
    kelas_filter = str(request.args.get("kelas", "")).strip()
    with get_db() as conn:
        paket = conn.execute("SELECT id, judul_ujian FROM paket_ujian WHERE id = ?", (paket_id,)).fetchone()
        if not paket:
            return jsonify({"success": False, "message": "Paket ujian tidak ditemukan."}), 404
        if kelas_filter and kelas_filter.upper() != "SEMUA":
            krow = conn.execute(
                "SELECT nama_kelas, kode_kelas FROM kelas WHERE UPPER(nama_kelas) = UPPER(?) OR UPPER(kode_kelas) = UPPER(?)",
                (kelas_filter, kelas_filter),
            ).fetchone()
            nama_k = krow["nama_kelas"] if krow else kelas_filter
            kode_k = krow["kode_kelas"] if krow else kelas_filter
            rows = conn.execute("SELECT id, kelas, kode_kelas FROM bank_soal WHERE paket_id = ?", (paket_id,)).fetchall()
            deleted, detached = _delete_or_detach_kelas_from_soal(conn, rows, nama_k, kode_k)
            total_affected = deleted + detached
            msg = f"{total_affected} soal kelas '{nama_k}' pada paket '{paket['judul_ujian']}' berhasil dihapus/dilepaskan."
        else:
            cur = conn.execute("DELETE FROM bank_soal WHERE paket_id = ?", (paket_id,))
            total_affected = cur.rowcount
            msg = f"{cur.rowcount} soal pada paket '{paket['judul_ujian']}' berhasil dihapus semua."
        conn.commit()
    return jsonify({"success": True, "deleted": total_affected, "message": msg})


@soal_bp.route("/hapus-semua/kelas", methods=["DELETE"])
@require_role("ADMIN_GURU")
def hapus_semua_soal_kelas():
    data = request.get_json(silent=True) or {}
    kelas_param = str(data.get("kelas") or request.args.get("kelas") or data.get("kode_kelas") or request.args.get("kode_kelas") or "").strip()
    paket_id_param = str(data.get("paket_id") or request.args.get("paket_id") or "").strip()

    if not kelas_param or kelas_param.upper() == "SEMUA":
        return jsonify({"success": False, "message": "Pilih kelas spesifik (misal VIA atau VIB) untuk hapus global."}), 400

    with get_db() as conn:
        krow = conn.execute(
            "SELECT nama_kelas, kode_kelas FROM kelas WHERE UPPER(nama_kelas) = UPPER(?) OR UPPER(kode_kelas) = UPPER(?)",
            (kelas_param, kelas_param),
        ).fetchone()
        nama_k = krow["nama_kelas"] if krow else kelas_param
        kode_k = krow["kode_kelas"] if krow else kelas_param

        if paket_id_param.isdigit():
            rows = conn.execute("SELECT id, kelas, kode_kelas FROM bank_soal WHERE paket_id = ?", (int(paket_id_param),)).fetchall()
        else:
            rows = conn.execute("SELECT id, kelas, kode_kelas FROM bank_soal").fetchall()
        deleted, detached = _delete_or_detach_kelas_from_soal(conn, rows, nama_k, kode_k)
        conn.commit()

    total_affected = deleted + detached
    return jsonify({
        "success": True,
        "deleted": total_affected,
        "kelas": nama_k,
        "kode_kelas": kode_k,
        "message": f"{deleted} soal dihapus dan {detached} soal multi-kelas dilepaskan dari kelas {nama_k} ({kode_k})." if detached else f"{deleted} soal untuk kelas {nama_k} ({kode_k}) berhasil dihapus.",
    })


def _build_local_image_map():
    """Membuat peta nama file lowercase -> URL lokal '/uploads/soal_images/<nama>'."""
    os.makedirs(UPLOAD_DIR, exist_ok=True)
    img_map = {}
    for fname in os.listdir(UPLOAD_DIR):
        if os.path.isfile(os.path.join(UPLOAD_DIR, fname)):
            img_map[fname.lower()] = f"/uploads/soal_images/{fname}"
    return img_map


def _resolve_img_field(raw_val, img_map, is_whole_image=False):
    text = str(raw_val or "").strip()
    if not text:
        return ""
    if is_whole_image:
        if text.startswith("/uploads/") or text.startswith("http"):
            return text
        return img_map.get(secure_filename(text).lower(), img_map.get(text.lower(), text))

    def repl(match):
        inner = match.group(1).strip()
        if inner.startswith("/uploads/") or inner.startswith("http"):
            return f"[IMG:{inner}]"
        resolved = img_map.get(secure_filename(inner).lower()) or img_map.get(inner.lower())
        return f"[IMG:{resolved}]" if resolved else match.group(0)

    return re.sub(r"\[IMG:([^\]]+)\]", repl, text, flags=re.IGNORECASE)


def _parse_raw_to_json(tipe, opsi_abcde, kunci_raw, img_map):
    tipe = str(tipe).strip().upper()
    kunci_str = _resolve_img_field(kunci_raw, img_map, False)

    if tipe == "PG":
        codes = ["A", "B", "C", "D", "E"]
        opsi = []
        for idx, val in enumerate(opsi_abcde):
            t = _resolve_img_field(val, img_map, False)
            if t:
                opsi.append({"kode": codes[idx], "teks": t})
        if len(opsi) < 2:
            raise ValueError("PG minimal memiliki 2 opsi.")
        k = kunci_str.upper()
        if k not in [o["kode"] for o in opsi]:
            raise ValueError(f"Kunci PG '{k}' tidak cocok dengan opsi.")
        return opsi, {"jawaban": k}

    if tipe == "BS":
        items = [x.strip() for x in kunci_str.split(";") if x.strip()]
        opsi, kunci = [], {}
        for i, item in enumerate(items, start=1):
            parts = item.rsplit("|", 1)
            if len(parts) != 2:
                raise ValueError(f"Format BS salah pada pernyataan ke-{i}. Gunakan 'Pernyataan|Benar'.")
            pid = f"p{i}"
            opsi.append({"id": pid, "pernyataan": parts[0].strip()})
            kunci[pid] = "Salah" if parts[1].strip().lower() == "salah" else "Benar"
        if not opsi:
            raise ValueError("BS minimal memiliki 1 pernyataan.")
        return opsi, kunci

    if tipe == "MJ":
        pairs = [x.strip() for x in kunci_str.split(";") if x.strip()]
        if len(pairs) < 2:
            raise ValueError("MJ minimal memiliki 2 pasangan.")
        premis, pasangan, kunci = [], [], {}
        for i, pair in enumerate(pairs, start=1):
            if "=" not in pair:
                raise ValueError(f"Format MJ salah pada pasangan ke-{i}. Gunakan 'Premis=Pasangan'.")
            left_raw, right_raw = [p.strip() for p in pair.rsplit("=", 1)]
            p_img, p_text = "", left_raw
            m = re.match(r"^\[IMG:(.*?)\]\s*(.*)$", left_raw, flags=re.IGNORECASE)
            if m:
                p_img = m.group(1).strip()
                p_text = m.group(2).strip()
            lid, rid = f"L{i}", f"R{i}"
            premis.append({"id": lid, "teks": p_text, "gambar_url": p_img})
            pasangan.append({"id": rid, "teks": right_raw})
            kunci[lid] = rid
        return {"premis": premis, "pasangan": pasangan}, kunci

    if tipe == "IS":
        variasi = [v.strip().lower() for v in kunci_str.split("|") if v.strip()]
        if not variasi:
            raise ValueError("Kunci Isian Singkat tidak boleh kosong.")
        return {"placeholder": "Ketik jawaban singkat Anda..."}, {"variasi": variasi}

    raise ValueError(f"Tipe soal '{tipe}' tidak dikenali (gunakan PG, BS, MJ, atau IS).")


@soal_bp.route("/upload-gambar", methods=["POST"])
@require_role("ADMIN_GURU")
def upload_gambar_satuan():
    file = request.files.get("file")
    if not file or not file.filename:
        return jsonify({"success": False, "message": "File gambar tidak ditemukan."}), 400
    os.makedirs(UPLOAD_DIR, exist_ok=True)
    safe = f"{int(time.time() * 1000)}_{secure_filename(file.filename)}"
    file.save(os.path.join(UPLOAD_DIR, safe))
    return jsonify({"success": True, "url": f"/uploads/soal_images/{safe}"})


@soal_bp.route("/upload-gambar-massal", methods=["POST"])
@require_role("ADMIN_GURU")
def upload_gambar_massal():
    files = request.files.getlist("files")
    if not files:
        return jsonify({"success": False, "message": "Tidak ada file gambar dipilih."}), 400
    os.makedirs(UPLOAD_DIR, exist_ok=True)
    saved = []
    for f in files:
        if f and f.filename:
            safe = secure_filename(f.filename)
            if not safe:
                continue
            f.save(os.path.join(UPLOAD_DIR, safe))
            saved.append(safe)
    return jsonify({"success": True, "count": len(saved), "files": saved})


@soal_bp.route("/simpan", methods=["POST"])
@require_role("ADMIN_GURU")
def simpan_soal_manual():
    data = request.get_json(silent=True) or {}
    img_map = _build_local_image_map()
    try:
        paket_id = int(data["paket_id"])
        tipe = str(data["tipe_soal"]).strip().upper()
        pertanyaan = str(data.get("pertanyaan", "")).strip()
        if not pertanyaan:
            raise ValueError("Pertanyaan wajib diisi.")
        gambar_url = _resolve_img_field(data.get("gambar_url", ""), img_map, True)
        bobot = float(data.get("bobot_skor", 10))
        ruang_lingkup_raw = str(data.get("ruang_lingkup", "")).strip()
        tp_raw = str(data.get("tujuan_pembelajaran", "")).strip()
        kelas_req = str(data.get("kelas", "")).strip()
        opsi_abcde = [data.get(f"opsi_{c}", "") for c in ["a", "b", "c", "d", "e"]]
        opsi_obj, kunci_obj = _parse_raw_to_json(tipe, opsi_abcde, data.get("kunci_jawaban", ""), img_map)
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 400

    with get_db() as conn:
        paket = conn.execute("SELECT id, kelas_target, kode_kelas FROM paket_ujian WHERE id = ?", (paket_id,)).fetchone()
        if not paket:
            return jsonify({"success": False, "message": "Paket ujian tidak ditemukan."}), 404

        if kelas_req and kelas_req.upper() != "SEMUA":
            kelas_final, kode_kelas_final = resolve_kelas_list(conn, kelas_req)
        elif str(paket["kelas_target"] or "").strip().upper() != "SEMUA":
            kelas_final, kode_kelas_final = resolve_kelas_list(conn, paket["kelas_target"])
        else:
            kelas_final, kode_kelas_final = "", ""

        rl_final, tp_final = sync_tp(conn, paket_id, ruang_lingkup_raw, tp_raw)
        cur = conn.execute(
            """
            INSERT INTO bank_soal (paket_id, tipe_soal, pertanyaan, gambar_url, opsi_json, kunci_json, bobot_skor, ruang_lingkup, tujuan_pembelajaran, kelas, kode_kelas)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                paket_id, tipe, pertanyaan, gambar_url,
                json.dumps(opsi_obj, ensure_ascii=False),
                json.dumps(kunci_obj, ensure_ascii=False),
                bobot, rl_final, tp_final, kelas_final, kode_kelas_final,
            ),
        )
        conn.commit()
        soal_id = cur.lastrowid

    return jsonify({
        "success": True,
        "soal_id": soal_id,
        "ruang_lingkup": rl_final,
        "tujuan_pembelajaran": tp_final,
        "kelas": kelas_final,
        "kode_kelas": kode_kelas_final,
    })


@soal_bp.route("/template-excel", methods=["GET"])
def download_template_excel():
    paket_id_raw = request.args.get("paket_id", "").strip()
    wb = Workbook()
    ws = wb.active
    ws.title = "Template_Soal"

    headers = [
        "tipe_soal", "ruang_lingkup", "tujuan_pembelajaran",
        "pertanyaan", "gambar_url",
        "opsi_a", "opsi_b", "opsi_c", "opsi_d", "opsi_e",
        "kunci_jawaban", "bobot_skor",
    ]
    ws.append(headers)
    fill = PatternFill("solid", fgColor="1E3A8A")
    tp_fill = PatternFill("solid", fgColor="065F46")
    font = Font(color="FFFFFF", bold=True)
    for col in range(1, len(headers) + 1):
        c = ws.cell(row=1, column=col)
        c.fill = tp_fill if col in (2, 3) else fill
        c.font = font
        c.alignment = Alignment(horizontal="center", vertical="center")

    samples = [
        ["PG", "Tata Surya", "TP 1 - Mengidentifikasi karakteristik planet dalam tata surya", "Perhatikan gambar planet berikut! Planet Merah adalah...", "mars.jpg", "Venus", "Mars", "Jupiter", "Saturnus", "Merkurius", "B", 10],
        ["PG", "Bangun Datar", "TP 2 - Mengenali sifat bangun datar segitiga", "Manakah bangun datar segitiga siku-siku di bawah ini?", "", "[IMG:opsi_a.png] Gambar A", "[IMG:opsi_b.png] Gambar B", "[IMG:opsi_c.png] Gambar C", "[IMG:opsi_d.png] Gambar D", "", "A", 10],
        ["BS", "Sistem Pernapasan", "TP 3 - Menganalisis organ dan mekanisme pernapasan manusia", "Tentukan Benar atau Salah pernyataan sistem pernapasan berikut:", "paru.png", "", "", "", "", "", "Pertukaran oksigen terjadi di alveolus|Benar; Diafragma berelaksasi saat menarik napas|Salah", 20],
        ["MJ", "Sistem Organ Tubuh", "TP 4 - Menghubungkan organ tubuh manusia dengan fungsinya", "Pasangkan gambar organ tubuh di kiri dengan fungsinya:", "", "", "", "", "", "", "[IMG:jantung.jpg] Jantung=Memompa darah; [IMG:paru.jpg] Paru-paru=Pertukaran oksigen; [IMG:ginjal.jpg] Ginjal=Menyaring darah", 30],
        ["IS", "Sejarah Kemerdekaan", "TP 5 - Mengenal tokoh proklamator kemerdekaan Indonesia", "Nama proklamator pada gambar adalah ________.", "soekarno.jpg", "", "", "", "", "", "Soekarno|Ir. Soekarno|Bung Karno", 20],
    ]
    for r in samples:
        ws.append(r)

    widths = [12, 22, 42, 40, 16, 20, 20, 20, 20, 16, 48, 12]
    for i, w in enumerate(widths, start=1):
        ws.column_dimensions[ws.cell(1, i).column_letter].width = w
    ws.freeze_panes = "A2"

    # Sheet daftar TP tersinkron (sesuai paket jika paket_id dikirim, atau semua TP tersimpan)
    with get_db() as conn:
        if paket_id_raw.isdigit():
            tp_rows = conn.execute(
                "SELECT ruang_lingkup, tujuan_pembelajaran FROM tujuan_pembelajaran WHERE paket_id = ? ORDER BY id ASC",
                (int(paket_id_raw),),
            ).fetchall()
        else:
            tp_rows = conn.execute(
                "SELECT DISTINCT ruang_lingkup, tujuan_pembelajaran FROM tujuan_pembelajaran ORDER BY id ASC"
            ).fetchall()
    if tp_rows:
        ws_tp = wb.create_sheet("Daftar_TP_Tersinkron")
        ws_tp.append(["ruang_lingkup", "tujuan_pembelajaran"])
        for col in (1, 2):
            c = ws_tp.cell(1, col)
            c.fill = tp_fill
            c.font = font
        for r in tp_rows:
            ws_tp.append([r["ruang_lingkup"], r["tujuan_pembelajaran"]])
        ws_tp.column_dimensions["A"].width = 30
        ws_tp.column_dimensions["B"].width = 58

    ws_g = wb.create_sheet("Petunjuk_Pengisian")
    guides = [
        ["PETUNJUK IMPOR SOAL EXCEL + GAMBAR + RUANG LINGKUP / TUJUAN PEMBELAJARAN (100% OFFLINE)"],
        ["1. Kolom B (ruang_lingkup) dan Kolom C (tujuan_pembelajaran) wajib diisi agar soal otomatis tersinkron ke sistem penilaian per TP."],
        ["2. Cukup tulis NAMA FILE GAMBAR (contoh: mars.jpg) di kolom gambar_url, atau [IMG:jantung.jpg] pada opsi PG / premis MJ."],
        ["3. Unggah semua file gambar sekaligus lewat tombol '2. Upload Gambar Soal Sekaligus' di Dasbor Admin."],
        ["4. Saat file Excel diimpor, sistem otomatis mensinkronkan daftar Ruang Lingkup Materi & TP untuk tampilan siswa dan halaman penilaian per TP."],
        ["5. Format kunci_jawaban: PG (A/B/C/D/E), BS (Pernyataan 1|Benar; Pernyataan 2|Salah), MJ (Premis 1=Pasangan 1; ...), IS (Kunci1|Kunci2)."],
    ]
    for g in guides:
        ws_g.append(g)
    ws_g.column_dimensions["A"].width = 115

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    resp = send_file(
        buf,
        as_attachment=True,
        download_name="Template_Bank_Soal_TP_CBT_Offline.xlsx",
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    return resp


@soal_bp.route("/import-excel/<int:paket_id>", methods=["POST"])
@require_role("ADMIN_GURU")
def import_excel(paket_id):
    file = request.files.get("file")
    if not file or not file.filename.lower().endswith(".xlsx"):
        return jsonify({"success": False, "message": "Wajib mengunggah file Excel (.xlsx)."}), 400

    try:
        wb = load_workbook(io.BytesIO(file.read()), data_only=True)
    except Exception:
        return jsonify({"success": False, "message": "File Excel rusak atau format tidak valid. Gunakan template .xlsx resmi."}), 400

    ws = wb["Template_Soal"] if "Template_Soal" in wb.sheetnames else wb.active
    img_map = _build_local_image_map()
    kelas_form = str(request.form.get("kelas", "")).strip()

    # Deteksi indeks kolom secara dinamis dari baris header (mendukung urutan baru B-C, urutan lama K-L, maupun format lama 10 kolom)
    header_row = [str(c or "").strip().lower() for c in next(ws.iter_rows(min_row=1, max_row=1, values_only=True), [])]

    def find_col(predicates, fallback=None):
        for i, h in enumerate(header_row):
            if any(p(h) for p in predicates):
                return i
        return fallback

    tipe_idx = find_col([lambda h: h == "tipe_soal", lambda h: "tipe" in h], 0)
    rl_idx = find_col([lambda h: "ruang_lingkup" in h, lambda h: "ruang lingkup" in h, lambda h: "materi" in h], None)
    tp_idx = find_col([lambda h: "tujuan_pembelajaran" in h, lambda h: "tujuan pembelajaran" in h, lambda h: h in ("tp", "ttp")], None)
    kelas_idx = find_col([lambda h: h == "kelas", lambda h: h == "kode_kelas"], None)
    tanya_idx = find_col([lambda h: "pertanyaan" in h, lambda h: h == "soal"], 1)
    img_idx = find_col([lambda h: "gambar" in h], 2)
    opsi_idxs = [
        find_col([lambda h, c=c: h == f"opsi_{c}" or h == f"opsi {c}"], 3 + k)
        for k, c in enumerate(["a", "b", "c", "d", "e"])
    ]
    kunci_idx = find_col([lambda h: "kunci" in h], 8)
    bobot_idx = find_col([lambda h: "bobot" in h or "skor" in h], 9)

    def cell(row_vals, idx):
        if idx is None or idx >= len(row_vals):
            return None
        return row_vals[idx]

    valid_rows, errors = [], []
    for row_idx, row in enumerate(ws.iter_rows(min_row=2, values_only=True), start=2):
        vals = list(row)
        if all(v is None or str(v).strip() == "" for v in vals):
            continue
        tipe = cell(vals, tipe_idx)
        pertanyaan = cell(vals, tanya_idx)
        gambar_url = cell(vals, img_idx)
        opsi_abcde = [cell(vals, i) for i in opsi_idxs]
        kunci_raw = cell(vals, kunci_idx)
        bobot_raw = cell(vals, bobot_idx)
        rl_raw = str(cell(vals, rl_idx) or "").strip()
        tp_raw = str(cell(vals, tp_idx) or "").strip()
        kelas_row = str(cell(vals, kelas_idx) or "").strip()
        try:
            if not str(pertanyaan or "").strip():
                raise ValueError("Pertanyaan kosong.")
            bobot = float(bobot_raw) if bobot_raw not in (None, "") else 10.0
            opsi_obj, kunci_obj = _parse_raw_to_json(tipe, opsi_abcde, kunci_raw, img_map)
            valid_rows.append((
                paket_id, str(tipe).strip().upper(), str(pertanyaan).strip(),
                _resolve_img_field(gambar_url, img_map, True),
                json.dumps(opsi_obj, ensure_ascii=False),
                json.dumps(kunci_obj, ensure_ascii=False),
                bobot, rl_raw, tp_raw, kelas_row,
            ))
        except Exception as e:
            errors.append(f"Baris {row_idx}: {str(e)}")

    synced_tp_set = set()
    with get_db() as conn:
        paket = conn.execute("SELECT id, kelas_target, kode_kelas FROM paket_ujian WHERE id = ?", (paket_id,)).fetchone()
        if not paket:
            return jsonify({"success": False, "message": "Paket ujian tidak ditemukan."}), 404

        default_kelas, default_kode_kelas = "", ""
        if kelas_form and kelas_form.upper() != "SEMUA":
            default_kelas, default_kode_kelas = resolve_kelas_list(conn, kelas_form)
        elif str(paket["kelas_target"] or "").strip().upper() != "SEMUA":
            default_kelas, default_kode_kelas = resolve_kelas_list(conn, paket["kelas_target"])

        if valid_rows:
            final_rows = []
            for r in valid_rows:
                rl_final, tp_final = sync_tp(conn, paket_id, r[7], r[8])
                if rl_final or tp_final:
                    synced_tp_set.add((rl_final, tp_final))
                if r[9] and r[9].upper() != "SEMUA":
                    k_final, kk_final = resolve_kelas_list(conn, r[9])
                else:
                    k_final, kk_final = default_kelas, default_kode_kelas
                final_rows.append((*r[:7], rl_final, tp_final, k_final, kk_final))
            conn.executemany(
                """
                INSERT INTO bank_soal (paket_id, tipe_soal, pertanyaan, gambar_url, opsi_json, kunci_json, bobot_skor, ruang_lingkup, tujuan_pembelajaran, kelas, kode_kelas)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                final_rows,
            )
            conn.commit()

    return jsonify({
        "success": True,
        "inserted": len(valid_rows),
        "synced_tp": len(synced_tp_set),
        "errors": errors,
        "message": f"{len(valid_rows)} soal berhasil diimpor & {len(synced_tp_set)} TP tersinkron ({len(errors)} baris gagal).",
    })
