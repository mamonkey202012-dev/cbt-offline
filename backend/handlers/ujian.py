import json
import random
from datetime import datetime
from flask import Blueprint, request, jsonify
from db import get_db
from handlers.auth import require_role

ujian_bp = Blueprint("ujian_bp", __name__, url_prefix="/api/ujian")


def kategori_nilai(nilai_100):
    n = float(nilai_100 or 0)
    if n >= 85:
        return "Sangat Baik"
    if n >= 75:
        return "Baik"
    if n >= 60:
        return "Cukup"
    return "Perlu Bimbingan"


def get_soal_for_student(conn, paket_id, student_kelas, student_kode_kelas="", with_kunci=True):
    """Ambil soal pada paket yang fokus pada kode unik kelas / kelas siswa (soal kelas lain tidak ikut masuk)."""
    cols = "id, tipe_soal, kunci_json, bobot_skor, ruang_lingkup, tujuan_pembelajaran, kelas, kode_kelas" if with_kunci else "id, tipe_soal, pertanyaan, gambar_url, opsi_json, ruang_lingkup, tujuan_pembelajaran, kelas, kode_kelas"
    kls = str(student_kelas or "").strip()
    kk = str(student_kode_kelas or "").strip()
    if not kk and kls:
        krow = conn.execute(
            "SELECT kode_kelas FROM kelas WHERE UPPER(TRIM(nama_kelas)) = UPPER(?)",
            (kls,),
        ).fetchone()
        if krow and krow["kode_kelas"]:
            kk = str(krow["kode_kelas"]).strip()
    return conn.execute(
        f"""
        SELECT {cols}
        FROM bank_soal
        WHERE paket_id = ?
          AND (
            (TRIM(COALESCE(kode_kelas, '')) = '' AND TRIM(COALESCE(kelas, '')) = '')
            OR UPPER(TRIM(COALESCE(kelas, ''))) = 'SEMUA'
            OR (TRIM(COALESCE(kode_kelas, '')) != '' AND UPPER(TRIM(kode_kelas)) = UPPER(?))
            OR (TRIM(COALESCE(kelas, '')) != '' AND UPPER(TRIM(kelas)) = UPPER(?))
          )
        ORDER BY id ASC
        """,
        (paket_id, kk, kls),
    ).fetchall()


def _hitung_penilaian_tp(soal_rows, answers_map):
    total_earned = 0.0
    total_max = 0.0
    tp_groups = {}

    for s in soal_rows:
        bobot = float(s["bobot_skor"])
        total_max += bobot

        rl = str(s["ruang_lingkup"] or "").strip() if "ruang_lingkup" in s.keys() else ""
        tp = str(s["tujuan_pembelajaran"] or "").strip() if "tujuan_pembelajaran" in s.keys() else ""
        rl_disp = rl or "Materi Umum"
        tp_disp = tp or (rl if rl else "Tujuan Pembelajaran Umum")
        gkey = (rl_disp.upper(), tp_disp.upper())

        if gkey not in tp_groups:
            tp_groups[gkey] = {
                "ruang_lingkup": rl_disp,
                "tujuan_pembelajaran": tp_disp,
                "jumlah_soal": 0,
                "benar_penuh": 0,
                "skor_diperoleh": 0.0,
                "skor_maksimal": 0.0,
            }

        grp = tp_groups[gkey]
        grp["jumlah_soal"] += 1
        grp["skor_maksimal"] += bobot

        entry = answers_map.get(str(s["id"])) or answers_map.get(s["id"])
        jawab = entry.get("jawaban") if isinstance(entry, dict) else None
        if not isinstance(jawab, dict) or not jawab:
            continue

        kunci = json.loads(s["kunci_json"])
        tipe = s["tipe_soal"]
        earned = 0.0

        if tipe == "PG":
            if str(jawab.get("jawaban", "")).strip().upper() == str(kunci.get("jawaban", "")).strip().upper():
                earned = bobot
        elif tipe in ("BS", "MJ"):
            keys = list(kunci.keys())
            if keys:
                benar = sum(1 for k in keys if jawab.get(k) == kunci[k])
                earned = (benar / len(keys)) * bobot
        elif tipe == "IS":
            teks = str(jawab.get("teks", "")).strip().lower()
            if teks in kunci.get("variasi", []):
                earned = bobot

        total_earned += earned
        grp["skor_diperoleh"] += earned
        if bobot > 0 and earned >= bobot - 1e-6:
            grp["benar_penuh"] += 1

    rekap_tp = []
    for grp in tp_groups.values():
        sk = round(grp["skor_diperoleh"], 2)
        sm = round(grp["skor_maksimal"], 2)
        persen = round((sk / sm) * 100, 2) if sm > 0 else 0.0
        rekap_tp.append({
            "ruang_lingkup": grp["ruang_lingkup"],
            "tujuan_pembelajaran": grp["tujuan_pembelajaran"],
            "jumlah_soal": grp["jumlah_soal"],
            "benar_penuh": grp["benar_penuh"],
            "skor_diperoleh": sk,
            "skor_maksimal": sm,
            "nilai_tp": persen,
            "kategori": kategori_nilai(persen),
        })

    skor_akhir = round(total_earned, 2)
    skor_maksimal = round(total_max, 2)
    nilai_final = round((total_earned / total_max) * 100, 2) if total_max > 0 else 0.0

    return {
        "skor_akhir": skor_akhir,
        "skor_maksimal": skor_maksimal,
        "nilai_final": nilai_final,
        "kategori_final": kategori_nilai(nilai_final),
        "rekap_tp": rekap_tp,
    }


def _hitung_skor(soal_rows, answers_map):
    return _hitung_penilaian_tp(soal_rows, answers_map)["skor_akhir"]


@ujian_bp.route("/sesi-aktif", methods=["GET"])
@require_role("SISWA")
def get_sesi_aktif():
    sesi_id = request.current_user["sesi_ujian_id"]
    with get_db() as conn:
        sesi = conn.execute(
            """
            SELECT s.*, p.judul_ujian, p.mapel, p.durasi_menit, p.acak_soal
            FROM sesi_ujian_siswa s
            JOIN paket_ujian p ON p.id = s.paket_id
            WHERE s.id = ?
            """,
            (sesi_id,),
        ).fetchone()
        if not sesi or sesi["status"] != "MENGERJAKAN":
            return jsonify({"success": False, "message": "Sesi ujian tidak aktif atau sudah berakhir."}), 403

        soal_rows = get_soal_for_student(conn, sesi["paket_id"], request.current_user["kelas"], with_kunci=False)
        krow = conn.execute(
            "SELECT kode_kelas FROM kelas WHERE UPPER(TRIM(nama_kelas)) = UPPER(?)",
            (str(request.current_user["kelas"] or "").strip(),),
        ).fetchone()
        stu_kode_kelas = krow["kode_kelas"] if krow and krow["kode_kelas"] else ""

    soal_list = []
    tp_summary_map = {}
    for r in soal_rows:
        opsi = json.loads(r["opsi_json"])
        if r["tipe_soal"] == "PG":
            random.shuffle(opsi)
        elif r["tipe_soal"] == "MJ":
            random.shuffle(opsi["pasangan"])
        rl = str(r["ruang_lingkup"] or "").strip()
        tp = str(r["tujuan_pembelajaran"] or "").strip()
        if rl or tp:
            key = (rl.upper(), tp.upper())
            if key not in tp_summary_map:
                tp_summary_map[key] = {"ruang_lingkup": rl or "Materi Umum", "tujuan_pembelajaran": tp or rl}
        soal_list.append({
            "soal_id": str(r["id"]),
            "tipe_soal": r["tipe_soal"],
            "pertanyaan": r["pertanyaan"],
            "gambar_url": r["gambar_url"],
            "ruang_lingkup": rl,
            "tujuan_pembelajaran": tp,
            "opsi": opsi,
        })

    if sesi["acak_soal"]:
        random.shuffle(soal_list)

    try:
        saved_answers = json.loads(sesi["detail_jawaban_json"] or "{}")
    except Exception:
        saved_answers = {}

    end_ms = int(datetime.fromisoformat(sesi["waktu_batas"]).timestamp() * 1000)
    now_ms = int(datetime.now().timestamp() * 1000)

    return jsonify({
        "success": True,
        "sesi": {
            "sesi_id": sesi["id"],
            "siswa": {
                "kode_unik": request.current_user.get("kode_unik") or "",
                "nama_lengkap": request.current_user["nama_lengkap"],
                "nisn": request.current_user["username_nisn"],
                "kelas": request.current_user["kelas"],
                "kode_kelas": stu_kode_kelas,
            },
            "paket": {"judul_ujian": sesi["judul_ujian"], "mapel": sesi["mapel"]},
            "tpList": list(tp_summary_map.values()),
        },
        "soal": soal_list,
        "savedAnswers": saved_answers,
        "pelanggaran": sesi["jumlah_pelanggaran"],
        "serverNowMs": now_ms,
        "endMs": end_ms,
    })


@ujian_bp.route("/sync", methods=["POST"])
@require_role("SISWA")
def sync_jawaban():
    sesi_id = request.current_user["sesi_ujian_id"]
    data = request.get_json(silent=True) or {}
    answers_json = json.dumps(data.get("answers", {}), ensure_ascii=False)

    with get_db() as conn:
        sesi = conn.execute("SELECT status FROM sesi_ujian_siswa WHERE id = ?", (sesi_id,)).fetchone()
        if not sesi or sesi["status"] != "MENGERJAKAN":
            return jsonify({"success": False, "lockedOrDone": True, "status": sesi["status"] if sesi else "HILANG"})
        conn.execute("UPDATE sesi_ujian_siswa SET detail_jawaban_json = ? WHERE id = ?", (answers_json, sesi_id))
        conn.commit()
    return jsonify({"success": True})


@ujian_bp.route("/pelanggaran", methods=["POST"])
@require_role("SISWA")
def catat_pelanggaran():
    sesi_id = request.current_user["sesi_ujian_id"]
    token = request.current_user["token"]
    data = request.get_json(silent=True) or {}
    try:
        jumlah = max(1, int(data.get("jumlah_pelanggaran", 1)))
    except Exception:
        jumlah = 1
    should_lock = bool(data.get("should_lock", False)) or jumlah > 3

    with get_db() as conn:
        if should_lock:
            cur = conn.execute(
                "UPDATE sesi_ujian_siswa SET jumlah_pelanggaran = MAX(jumlah_pelanggaran, ?), status = 'TERKUNCI' WHERE id = ? AND status = 'MENGERJAKAN'",
                (jumlah, sesi_id),
            )
            if cur.rowcount > 0:
                conn.execute("DELETE FROM sessions WHERE token = ?", (token,))
        else:
            conn.execute(
                "UPDATE sesi_ujian_siswa SET jumlah_pelanggaran = MAX(jumlah_pelanggaran, ?) WHERE id = ? AND status = 'MENGERJAKAN'",
                (jumlah, sesi_id),
            )
        conn.commit()
    return jsonify({"success": True, "locked": should_lock})


@ujian_bp.route("/submit", methods=["POST"])
@require_role("SISWA")
def submit_ujian():
    sesi_id = request.current_user["sesi_ujian_id"]
    token = request.current_user["token"]
    data = request.get_json(silent=True) or {}
    answers_map = data.get("answers", {})
    if not isinstance(answers_map, dict):
        answers_map = {}
    answers_json = json.dumps(answers_map, ensure_ascii=False)
    waktu_selesai = datetime.now().isoformat()

    with get_db() as conn:
        sesi = conn.execute(
            """
            SELECT s.id, s.paket_id, s.status, s.waktu_mulai, s.jumlah_pelanggaran,
                   p.judul_ujian, p.mapel, p.kode_ujian
            FROM sesi_ujian_siswa s
            JOIN paket_ujian p ON p.id = s.paket_id
            WHERE s.id = ?
            """,
            (sesi_id,),
        ).fetchone()
        if not sesi:
            return jsonify({"success": False, "message": "Sesi tidak ditemukan."}), 404
        if sesi["status"] != "MENGERJAKAN":
            return jsonify({"success": False, "message": f"Sesi ujian tidak dapat dikumpulkan (status: {sesi['status']})."}), 403

        soal_rows = get_soal_for_student(conn, sesi["paket_id"], request.current_user["kelas"], with_kunci=True)
        hasil_nilai = _hitung_penilaian_tp(soal_rows, answers_map)
        rekap_tp_json = json.dumps(hasil_nilai["rekap_tp"], ensure_ascii=False)

        conn.execute(
            """
            UPDATE sesi_ujian_siswa
            SET waktu_selesai = ?, status = 'SELESAI',
                skor_akhir = ?, skor_maksimal = ?, nilai_final = ?,
                rekap_tp_json = ?, detail_jawaban_json = ?
            WHERE id = ?
            """,
            (
                waktu_selesai,
                hasil_nilai["skor_akhir"],
                hasil_nilai["skor_maksimal"],
                hasil_nilai["nilai_final"],
                rekap_tp_json,
                answers_json,
                sesi_id,
            ),
        )
        conn.execute("DELETE FROM sessions WHERE token = ?", (token,))
        conn.commit()

    hasil_payload = {
        "sesi_id": sesi_id,
        "siswa": {
            "kode_unik": request.current_user.get("kode_unik") or "",
            "nama_lengkap": request.current_user["nama_lengkap"],
            "nisn": request.current_user["username_nisn"],
            "kelas": request.current_user["kelas"],
        },
        "paket": {
            "kode_ujian": sesi["kode_ujian"],
            "judul_ujian": sesi["judul_ujian"],
            "mapel": sesi["mapel"],
        },
        "waktu_mulai": sesi["waktu_mulai"],
        "waktu_selesai": waktu_selesai,
        "jumlah_pelanggaran": sesi["jumlah_pelanggaran"],
        "status": "SELESAI",
        "skor_akhir": hasil_nilai["skor_akhir"],
        "skor_maksimal": hasil_nilai["skor_maksimal"],
        "nilai_final": hasil_nilai["nilai_final"],
        "kategori_final": hasil_nilai["kategori_final"],
        "rekap_tp": hasil_nilai["rekap_tp"],
    }

    return jsonify({
        "success": True,
        "skor_akhir": hasil_nilai["skor_akhir"],
        "skor_maksimal": hasil_nilai["skor_maksimal"],
        "nilai_final": hasil_nilai["nilai_final"],
        "kategori_final": hasil_nilai["kategori_final"],
        "rekap_tp": hasil_nilai["rekap_tp"],
        "hasil": hasil_payload,
    })