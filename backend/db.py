import os
import json
import random
import sqlite3

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB_PATH = os.path.join(BASE_DIR, "database", "cbt_offline.db")
SCHEMA_PATH = os.path.join(BASE_DIR, "database", "schema.sql")
UPLOAD_DIR = os.path.join(BASE_DIR, "uploads", "soal_images")

_KODE_CHARS = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def generate_kode_unik(conn, prefix="SW"):
    """Menghasilkan kode unik siswa (misal SW-7K4M9X) yang dijamin belum dipakai."""
    for _ in range(100):
        suffix = "".join(random.choice(_KODE_CHARS) for _ in range(6))
        kode = f"{prefix}-{suffix}"
        exists = conn.execute(
            "SELECT 1 FROM users WHERE UPPER(kode_unik) = ? OR UPPER(username_nisn) = ?",
            (kode, kode),
        ).fetchone()
        if not exists:
            return kode
    raise RuntimeError("Gagal menghasilkan kode unik siswa.")


def generate_kode_kelas(conn, prefix="KLS"):
    """Menghasilkan kode unik kelas (misal KLS-7K4M) yang dijamin belum dipakai."""
    for _ in range(100):
        suffix = "".join(random.choice(_KODE_CHARS) for _ in range(4))
        kode = f"{prefix}-{suffix}"
        exists = conn.execute(
            "SELECT 1 FROM kelas WHERE UPPER(kode_kelas) = ?",
            (kode,),
        ).fetchone()
        if not exists:
            return kode
    raise RuntimeError("Gagal menghasilkan kode unik kelas.")


def ensure_kelas(conn, nama_kelas):
    """Pastikan kelas ada di tabel kelas (lengkap dengan kode_kelas unik) dan kembalikan (nama_kelas, kode_kelas)."""
    clean = str(nama_kelas or "").strip()
    if not clean or clean == "-" or clean.upper() == "SEMUA":
        return clean, ""
    existing = conn.execute(
        "SELECT id, nama_kelas, kode_kelas FROM kelas WHERE UPPER(nama_kelas) = UPPER(?) OR UPPER(kode_kelas) = UPPER(?)",
        (clean, clean),
    ).fetchone()
    if existing:
        kode = existing["kode_kelas"]
        if not kode:
            kode = generate_kode_kelas(conn)
            conn.execute("UPDATE kelas SET kode_kelas = ? WHERE id = ?", (kode, existing["id"]))
        return existing["nama_kelas"], kode
    kode = generate_kode_kelas(conn)
    conn.execute("INSERT INTO kelas (kode_kelas, nama_kelas) VALUES (?, ?)", (kode, clean))
    return clean, kode


def resolve_kelas_list(conn, kelas_input):
    """Ubah string/list kelas (misal 'VIA, VIB' atau ['VIA', 'VIB'] atau 'SEMUA') menjadi (kelas_str, kode_kelas_str)."""
    if isinstance(kelas_input, (list, tuple)):
        raw_items = [str(x or "").strip() for x in kelas_input if str(x or "").strip()]
    else:
        raw_items = [x.strip() for x in str(kelas_input or "").split(",") if x.strip()]

    if not raw_items or any(x.upper() == "SEMUA" for x in raw_items):
        return "SEMUA", ""

    names, codes = [], []
    seen = set()
    for item in raw_items:
        if item == "-":
            continue
        nama, kode = ensure_kelas(conn, item)
        if nama and nama.upper() not in seen:
            seen.add(nama.upper())
            names.append(nama)
            if kode:
                codes.append(kode)
    if not names:
        return "SEMUA", ""
    return ", ".join(names), ",".join(codes)


def soal_matches_kelas(soal_kelas, soal_kode_kelas, target_kelas, target_kode_kelas="", allow_universal=False):
    """Cek kecocokan eksak antara tag kelas/kode_kelas soal (bisa multi-kelas dipisah koma) dengan 1 kelas target."""
    sk_list = [x.strip().upper() for x in str(soal_kelas or "").split(",") if x.strip()]
    skk_list = [x.strip().upper() for x in str(soal_kode_kelas or "").split(",") if x.strip()]

    if allow_universal and ((not sk_list and not skk_list) or "SEMUA" in sk_list):
        return True

    tk = str(target_kelas or "").strip().upper()
    tkk = str(target_kode_kelas or "").strip().upper()
    if tkk and tkk in skk_list:
        return True
    if tk and tk in sk_list:
        return True
    return False


def sync_tp(conn, paket_id, ruang_lingkup, tujuan_pembelajaran):
    """Sinkronkan ruang lingkup materi & tujuan pembelajaran ke tabel master tujuan_pembelajaran."""
    rl = str(ruang_lingkup or "").strip()
    tp = str(tujuan_pembelajaran or "").strip()
    if not rl and not tp:
        return "", ""
    rl_final = rl or "Materi Umum"
    tp_final = tp or rl_final
    existing = conn.execute(
        """
        SELECT ruang_lingkup, tujuan_pembelajaran FROM tujuan_pembelajaran
        WHERE paket_id = ? AND UPPER(ruang_lingkup) = UPPER(?) AND UPPER(tujuan_pembelajaran) = UPPER(?)
        """,
        (paket_id, rl_final, tp_final),
    ).fetchone()
    if existing:
        return existing["ruang_lingkup"], existing["tujuan_pembelajaran"]
    conn.execute(
        "INSERT OR IGNORE INTO tujuan_pembelajaran (paket_id, ruang_lingkup, tujuan_pembelajaran) VALUES (?, ?, ?)",
        (paket_id, rl_final, tp_final),
    )
    return rl_final, tp_final


class _ClosingConnection(sqlite3.Connection):
    """Koneksi SQLite yang otomatis commit/rollback DAN menutup handle saat keluar dari blok `with`."""
    def __exit__(self, exc_type, exc_val, exc_tb):
        try:
            return super().__exit__(exc_type, exc_val, exc_tb)
        finally:
            self.close()


def get_db():
    conn = sqlite3.connect(DB_PATH, timeout=15.0, check_same_thread=False, factory=_ClosingConnection)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 15000;")
    conn.execute("PRAGMA synchronous = NORMAL;")
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def init_db():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    os.makedirs(UPLOAD_DIR, exist_ok=True)

    with get_db() as conn:
        conn.execute("PRAGMA journal_mode = WAL;")
        with open(SCHEMA_PATH, "r", encoding="utf-8") as f:
            conn.executescript(f.read())

        # Migrasi aman untuk database lama yang belum memiliki kolom kode_unik / kode_kelas / TP / skor TP
        kelas_cols = {row["name"] for row in conn.execute("PRAGMA table_info(kelas)").fetchall()}
        if "kode_kelas" not in kelas_cols:
            conn.execute("ALTER TABLE kelas ADD COLUMN kode_kelas TEXT")
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_kelas_kode_kelas ON kelas(kode_kelas)")

        cols = {row["name"] for row in conn.execute("PRAGMA table_info(users)").fetchall()}
        if "kode_unik" not in cols:
            conn.execute("ALTER TABLE users ADD COLUMN kode_unik TEXT")
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_users_kode_unik ON users(kode_unik)")

        paket_cols = {row["name"] for row in conn.execute("PRAGMA table_info(paket_ujian)").fetchall()}
        if "kode_kelas" not in paket_cols:
            conn.execute("ALTER TABLE paket_ujian ADD COLUMN kode_kelas TEXT DEFAULT ''")

        soal_cols = {row["name"] for row in conn.execute("PRAGMA table_info(bank_soal)").fetchall()}
        if "ruang_lingkup" not in soal_cols:
            conn.execute("ALTER TABLE bank_soal ADD COLUMN ruang_lingkup TEXT DEFAULT ''")
        if "tujuan_pembelajaran" not in soal_cols:
            conn.execute("ALTER TABLE bank_soal ADD COLUMN tujuan_pembelajaran TEXT DEFAULT ''")
        if "kelas" not in soal_cols:
            conn.execute("ALTER TABLE bank_soal ADD COLUMN kelas TEXT DEFAULT ''")
        if "kode_kelas" not in soal_cols:
            conn.execute("ALTER TABLE bank_soal ADD COLUMN kode_kelas TEXT DEFAULT ''")

        sesi_cols = {row["name"] for row in conn.execute("PRAGMA table_info(sesi_ujian_siswa)").fetchall()}
        if "skor_maksimal" not in sesi_cols:
            conn.execute("ALTER TABLE sesi_ujian_siswa ADD COLUMN skor_maksimal REAL NOT NULL DEFAULT 0.0")
        if "nilai_final" not in sesi_cols:
            conn.execute("ALTER TABLE sesi_ujian_siswa ADD COLUMN nilai_final REAL NOT NULL DEFAULT 0.0")
        if "rekap_tp_json" not in sesi_cols:
            conn.execute("ALTER TABLE sesi_ujian_siswa ADD COLUMN rekap_tp_json TEXT DEFAULT '[]'")

        # Seed akun default jika tabel users masih kosong
        if conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0:
            default_users = [
                (None, "admin", "admin123", "Administrator Sekolah", "ADMIN_GURU", "-"),
                ("GEN", "0081234567", "123456", "Budi Santoso", "SISWA", "XII IPA 1"),
                ("GEN", "0087654321", "123456", "Siti Rahma", "SISWA", "XII IPA 1"),
            ]
            for kode_flag, uname, pw, nama, role, kls in default_users:
                kode_u = generate_kode_unik(conn) if kode_flag == "GEN" else None
                conn.execute(
                    "INSERT INTO users (kode_unik, username_nisn, password, nama_lengkap, role, kelas) VALUES (?, ?, ?, ?, ?, ?)",
                    (kode_u, uname, pw, nama, role, kls),
                )

        # Backfill kode_unik untuk siswa lama yang belum memilikinya
        siswa_tanpa_kode = conn.execute(
            "SELECT id FROM users WHERE role = 'SISWA' AND (kode_unik IS NULL OR TRIM(kode_unik) = '')"
        ).fetchall()
        for row in siswa_tanpa_kode:
            conn.execute("UPDATE users SET kode_unik = ? WHERE id = ?", (generate_kode_unik(conn), row["id"]))

        # Sinkronisasi daftar kelas dari tabel users & paket_ujian ke tabel kelas + backfill kode_kelas
        existing_kelas = conn.execute(
            "SELECT DISTINCT TRIM(kelas) AS k FROM users WHERE role = 'SISWA' AND kelas IS NOT NULL AND TRIM(kelas) != '' AND TRIM(kelas) != '-'"
        ).fetchall()
        for row in existing_kelas:
            ensure_kelas(conn, row["k"])
        existing_paket_kelas = conn.execute(
            "SELECT DISTINCT TRIM(kelas_target) AS k FROM paket_ujian WHERE kelas_target IS NOT NULL AND TRIM(kelas_target) != '' AND UPPER(TRIM(kelas_target)) != 'SEMUA'"
        ).fetchall()
        for row in existing_paket_kelas:
            if "," not in row["k"]:
                ensure_kelas(conn, row["k"])
        if conn.execute("SELECT COUNT(*) FROM kelas").fetchone()[0] == 0:
            ensure_kelas(conn, "XII IPA 1")

        # Backfill kode_kelas untuk kelas lama yang belum memilikinya
        kelas_tanpa_kode = conn.execute(
            "SELECT id FROM kelas WHERE kode_kelas IS NULL OR TRIM(kode_kelas) = ''"
        ).fetchall()
        for row in kelas_tanpa_kode:
            conn.execute("UPDATE kelas SET kode_kelas = ? WHERE id = ?", (generate_kode_kelas(conn), row["id"]))

        # Seed 1 paket ujian + 4 contoh tipe soal jika masih kosong
        if conn.execute("SELECT COUNT(*) FROM paket_ujian").fetchone()[0] == 0:
            cur = conn.execute(
                """
                INSERT INTO paket_ujian (kode_ujian, judul_ujian, mapel, kelas_target, durasi_menit, token_ujian, status_ujian, acak_soal)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                ("UJN-001", "PAS Ganjil Pengetahuan Umum 2026", "IPA & IPS Terpadu", "XII IPA 1", 45, "CBT123", "AKTIF", 1),
            )
            paket_id = cur.lastrowid

            sample_soal = [
                (
                    paket_id, "PG",
                    "Planet yang dikenal sebagai Planet Merah di tata surya kita adalah...", "",
                    json.dumps([
                        {"kode": "A", "teks": "Venus"},
                        {"kode": "B", "teks": "Mars"},
                        {"kode": "C", "teks": "Jupiter"},
                        {"kode": "D", "teks": "Saturnus"},
                        {"kode": "E", "teks": "Merkurius"},
                    ]),
                    json.dumps({"jawaban": "B"}), 20.0,
                    "Tata Surya", "TP 1 - Mengidentifikasi karakteristik planet dalam tata surya",
                ),
                (
                    paket_id, "BS",
                    "Perhatikan pernyataan tentang sistem pernapasan manusia berikut:", "",
                    json.dumps([
                        {"id": "p1", "pernyataan": "Pertukaran oksigen terjadi di alveolus."},
                        {"id": "p2", "pernyataan": "Diafragma berelaksasi saat menarik napas."},
                        {"id": "p3", "pernyataan": "Trakea memiliki cincin tulang rawan."},
                    ]),
                    json.dumps({"p1": "Benar", "p2": "Salah", "p3": "Benar"}), 30.0,
                    "Sistem Pernapasan", "TP 2 - Menganalisis organ dan mekanisme pernapasan manusia",
                ),
                (
                    paket_id, "MJ",
                    "Pasangkan negara di sisi kiri dengan ibu kotanya yang tepat:", "",
                    json.dumps({
                        "premis": [
                            {"id": "L1", "teks": "Indonesia", "gambar_url": ""},
                            {"id": "L2", "teks": "Jepang", "gambar_url": ""},
                            {"id": "L3", "teks": "Prancis", "gambar_url": ""},
                        ],
                        "pasangan": [
                            {"id": "R1", "teks": "Jakarta"},
                            {"id": "R2", "teks": "Tokyo"},
                            {"id": "R3", "teks": "Paris"},
                        ],
                    }),
                    json.dumps({"L1": "R1", "L2": "R2", "L3": "R3"}), 30.0,
                    "Geografi Dunia", "TP 3 - Menghubungkan negara dengan ibu kotanya",
                ),
                (
                    paket_id, "IS",
                    "Proklamator kemerdekaan sekaligus Presiden pertama Republik Indonesia adalah ________.", "",
                    json.dumps({"placeholder": "Ketik jawaban singkat Anda..."}),
                    json.dumps({"variasi": ["soekarno", "ir. soekarno", "bung karno"]}), 20.0,
                    "Sejarah Kemerdekaan", "TP 4 - Mengenal tokoh proklamator kemerdekaan Indonesia",
                ),
            ]
            conn.executemany(
                "INSERT INTO bank_soal (paket_id, tipe_soal, pertanyaan, gambar_url, opsi_json, kunci_json, bobot_skor, ruang_lingkup, tujuan_pembelajaran) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                sample_soal,
            )

        # Backfill TP untuk contoh soal bawaan yang belum memiliki ruang_lingkup/tujuan_pembelajaran
        default_tp_map = [
            ("%Planet Merah%", "Tata Surya", "TP 1 - Mengidentifikasi karakteristik planet dalam tata surya"),
            ("%sistem pernapasan%", "Sistem Pernapasan", "TP 2 - Menganalisis organ dan mekanisme pernapasan manusia"),
            ("%ibu kotanya%", "Geografi Dunia", "TP 3 - Menghubungkan negara dengan ibu kotanya"),
            ("%Proklamator kemerdekaan%", "Sejarah Kemerdekaan", "TP 4 - Mengenal tokoh proklamator kemerdekaan Indonesia"),
        ]
        for pat, rl, tp in default_tp_map:
            conn.execute(
                """
                UPDATE bank_soal
                SET ruang_lingkup = ?, tujuan_pembelajaran = ?
                WHERE pertanyaan LIKE ? AND (tujuan_pembelajaran IS NULL OR TRIM(tujuan_pembelajaran) = '')
                """,
                (rl, tp, pat),
            )

        # Sinkronisasi kode_kelas pada paket_ujian dan bank_soal yang belum terisi
        for p in conn.execute("SELECT id, kelas_target, kode_kelas FROM paket_ujian").fetchall():
            kt = str(p["kelas_target"] or "").strip()
            kk = str(p["kode_kelas"] or "").strip()
            if kt and kt.upper() != "SEMUA" and "," not in kt:
                kt_canon, kk_canon = ensure_kelas(conn, kt)
                if kk != kk_canon or kt != kt_canon:
                    conn.execute("UPDATE paket_ujian SET kelas_target = ?, kode_kelas = ? WHERE id = ?", (kt_canon, kk_canon, p["id"]))
                kk = kk_canon
                kt = kt_canon
            # Backfill soal lama yang belum memiliki kelas/kode_kelas dari paket induknya
            conn.execute(
                """
                UPDATE bank_soal
                SET kelas = ?, kode_kelas = ?
                WHERE paket_id = ? AND (kelas IS NULL OR TRIM(kelas) = '') AND (kode_kelas IS NULL OR TRIM(kode_kelas) = '')
                """,
                (kt if kt.upper() != "SEMUA" else "", kk, p["id"]),
            )

        # Sinkronisasi master tabel tujuan_pembelajaran dari semua soal yang sudah ada
        existing_tps = conn.execute(
            """
            SELECT DISTINCT paket_id, ruang_lingkup, tujuan_pembelajaran
            FROM bank_soal
            WHERE TRIM(COALESCE(ruang_lingkup, '')) != '' OR TRIM(COALESCE(tujuan_pembelajaran, '')) != ''
            """
        ).fetchall()
        for row in existing_tps:
            sync_tp(conn, row["paket_id"], row["ruang_lingkup"], row["tujuan_pembelajaran"])

        conn.commit()