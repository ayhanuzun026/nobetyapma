"""
Kadro hazırlama — Excel/CSV'den mazeret portalı kadro dosyası üretir.

NEDEN AYRI SCRIPT: sistemin ham TC'ye ihtiyacı yok, yalnız tuzlanmış hash'ine.
Bu script TC ve telefonu YERELDE okuyup hash'ler; çıktı dosyasında (kadro.json)
yalnız { ad, sicil, birim, telefonHash, tcSon6Hash } bulunur. Ham TC hiçbir
ağa, hiçbir sunucuya, hiçbir log'a gitmez.

Hash'ler functions/kadro_portal.py içindeki fonksiyonlarla üretilir — sunucu
tarafıyla birebir aynı olması bu şekilde garanti edilir (kopyala-yapıştır
hash kodu zamanla ayrışır).

KULLANIM
--------
    set KADRO_TUZ=<uzun-rastgele-bir-metin>      # Windows (cmd)
    $env:KADRO_TUZ = "<uzun-rastgele-bir-metin>"  # Windows (PowerShell)

    python scripts/kadro_hazirla.py kadro.xlsx --ad "Ad Soyad" --telefon "Telefon" --tc "TC"

    # Sütunları harfle vermek istemezseniz 1'den başlayan index:
    python scripts/kadro_hazirla.py kadro.xlsx --ad 1 --telefon 2 --tc 3 --sicil 4

    # İlk satır başlık değilse:
    python scripts/kadro_hazirla.py kadro.csv --basliksiz --ad 1 --telefon 2 --tc 3

    # İkinci sayfada ilk üç satır başlıksa:
    python scripts/kadro_hazirla.py kadro.xlsx --sayfa 2 --atla 3 --basliksiz --ad 2 --telefon 7 --tc 3

TUZ, Cloud Functions ortamındaki KADRO_TUZ ile AYNI olmalıdır; değiştirilirse
tüm kadro yeniden yüklenmelidir.
"""

import argparse
import csv
import io
import json
import os
import re
import sys

_BURASI = os.path.dirname(os.path.abspath(__file__))
_FUNCTIONS = os.path.join(os.path.dirname(_BURASI), "functions")
if _FUNCTIONS not in sys.path:
    sys.path.insert(0, _FUNCTIONS)

import kadro_portal as kp  # noqa: E402  (yol ayarından sonra)

VARSAYILAN_CIKTI = "kadro.json"


# ------------------------------------------------------------------
# Girdi okuma
# ------------------------------------------------------------------

def _hucre(metin):
    return "" if metin is None else str(metin).strip()


def _satirlari_oku(yol, basliksiz, sayfa=1, atla=0):
    """(basliklar, satirlar) döndürür. xlsx için openpyxl, aksi halde CSV."""
    if sayfa < 1 or atla < 0:
        sys.exit("Sayfa numarası en az 1, atlanacak satır sayısı en az 0 olmalıdır.")
    uzanti = os.path.splitext(yol)[1].lower()
    if uzanti in (".xlsx", ".xlsm"):
        try:
            from openpyxl import load_workbook
        except ImportError:
            sys.exit(
                "openpyxl bulunamadı. Kur: python -m pip install openpyxl\n"
                "(functions/venv içinden: functions\\venv\\Scripts\\python scripts\\kadro_hazirla.py ...)"
            )
        wb = load_workbook(yol, data_only=True, read_only=True)
        try:
            if sayfa > len(wb.worksheets):
                sys.exit("Seçilen Excel sayfası bulunamadı.")
            ws = wb.worksheets[sayfa - 1]
            satirlar = [[_hucre(c) for c in satir] for satir in ws.iter_rows(min_row=atla + 1, values_only=True)]
        finally:
            wb.close()
    else:
        if sayfa != 1:
            sys.exit("Sayfa seçimi yalnızca Excel dosyaları için kullanılabilir.")
        # Türkçe Excel'in kaydettiği CSV'ler çoğu zaman cp1254; utf-8 dene, düş.
        ham = open(yol, "rb").read()
        for kodlama in ("utf-8-sig", "cp1254", "latin-1"):
            try:
                metin = ham.decode(kodlama)
                break
            except UnicodeDecodeError:
                continue
        else:
            sys.exit("Dosya kodlaması çözülemedi (utf-8 / cp1254 denendi).")
        # Ayırıcı: noktalı virgül mü virgül mü — başlık satırına göre karar ver
        ilk = next(iter(metin.splitlines()[atla:]), "")
        ayirici = ";" if ilk.count(";") > ilk.count(",") else ","
        satirlar = [[_hucre(c) for c in row] for i, row in enumerate(csv.reader(io.StringIO(metin), delimiter=ayirici)) if i >= atla]

    satirlar = [s for s in satirlar if any(s)]
    if not satirlar:
        sys.exit("Dosya boş.")

    if basliksiz:
        return [], satirlar
    return satirlar[0], satirlar[1:]


def _sutun_indeksi(basliklar, secim, satir_sayisi, alan_adi):
    """
    'Ad Soyad' -> başlık eşleşmesi; '3' -> 1'den başlayan sütun.
    Başlık eşleşmesi büyük/küçük harf ve Türkçe karakter duyarsızdır.
    """
    ham = str(secim).strip()
    if re.fullmatch(r"\d+", ham):
        indeks = int(ham) - 1
        if indeks < 0 or indeks >= satir_sayisi:
            sys.exit(f"{alan_adi}: {secim}. sütun dosyada yok.")
        return indeks

    def sadeles(metin):
        metin = str(metin).strip().lower().replace("ı", "i").replace("İ", "i")
        return re.sub(r"[^a-z0-9]+", "", metin)

    hedef = sadeles(ham)
    for i, baslik in enumerate(basliklar):
        if sadeles(baslik) == hedef:
            return i
    # Kısmi eşleşme (ör. 'telefon' -> 'Telefon Numarası')
    for i, baslik in enumerate(basliklar):
        if hedef and hedef in sadeles(baslik):
            return i
    mevcut = ", ".join(b for b in basliklar if str(b).strip()) or "(başlık yok)"
    sys.exit(f"{alan_adi}: '{secim}' sütunu bulunamadı. Dosyadaki başlıklar: {mevcut}")


def _telefon_esnetik(ham):
    """
    Kadro listelerinde telefon '+90 (532) 123 45 67' gibi gelir; telefonda
    '5' ile başlama şartını burada gevşetiyoruz (başındaki 0/+90 zaten atılır,
    kalan 10 hane kabul edilir) — böylece 0212 gibi sabit hatlı kayıtlar da
    yüklenebilir, ama uyarı olarak raporlanır.
    """
    rakamlar = re.sub(r"\D", "", str(ham or ""))
    if len(rakamlar) == 12 and rakamlar.startswith("90"):
        rakamlar = rakamlar[2:]
    elif len(rakamlar) == 11 and rakamlar.startswith("0"):
        rakamlar = rakamlar[1:]
    if len(rakamlar) != 10:
        raise ValueError(f"10 hane değil ({len(rakamlar)} hane)")
    return rakamlar


# ------------------------------------------------------------------
# Ana akış
# ------------------------------------------------------------------

def main():
    ap = argparse.ArgumentParser(
        description="Excel/CSV kadro listesinden mazeret portalı kadro.json üretir.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    ap.add_argument("dosya", help="Kaynak kadro dosyası (.xlsx, .xlsm, .csv)")
    ap.add_argument("--ad", required=True, help="Ad Soyad sütunu (başlık veya 1'den başlayan index)")
    ap.add_argument("--telefon", required=True, help="Telefon sütunu")
    ap.add_argument("--tc", required=True, help="TC kimlik numarası sütunu (yalnız son 6 hane kullanılır)")
    ap.add_argument("--sicil", default=None, help="Sicil/kurum kodu sütunu (önerilir — eşleştirme bununla yapılır)")
    ap.add_argument("--birim", default=None, help="Birim sütunu (opsiyonel)")
    ap.add_argument("--basliksiz", action="store_true", help="İlk satır başlık değil, doğrudan veri")
    ap.add_argument("--sayfa", type=int, default=1, help="Excel sayfa sırası (1'den başlar)")
    ap.add_argument("--atla", type=int, default=0, help="Başlık okunmadan önce atlanacak satır sayısı")
    ap.add_argument("--cikti", default=VARSAYILAN_CIKTI, help=f"Çıktı dosyası (varsayılan: {VARSAYILAN_CIKTI})")
    args = ap.parse_args()

    if not os.environ.get("KADRO_TUZ", "").strip():
        sys.exit(
            "KADRO_TUZ tanımlı değil.\n\n"
            "Bu değer hash'lerin tuzudur ve Cloud Functions ortamındaki KADRO_TUZ ile\n"
            "AYNI olmalıdır. Uzun ve rastgele bir metin seçin, kimseyle paylaşmayın:\n\n"
            "  PowerShell:  $env:KADRO_TUZ = \"uzun-rastgele-metin\"\n"
            "  cmd:         set KADRO_TUZ=uzun-rastgele-metin"
        )

    if not os.path.isfile(args.dosya):
        sys.exit(f"Dosya bulunamadı: {args.dosya}")

    basliklar, satirlar = _satirlari_oku(args.dosya, args.basliksiz, args.sayfa, args.atla)
    if not satirlar:
        sys.exit("Veri satırı yok.")
    sutun_sayisi = max(len(s) for s in satirlar)

    i_ad = _sutun_indeksi(basliklar, args.ad, sutun_sayisi, "--ad")
    i_tel = _sutun_indeksi(basliklar, args.telefon, sutun_sayisi, "--telefon")
    i_tc = _sutun_indeksi(basliklar, args.tc, sutun_sayisi, "--tc")
    i_sicil = _sutun_indeksi(basliklar, args.sicil, sutun_sayisi, "--sicil") if args.sicil else None
    i_birim = _sutun_indeksi(basliklar, args.birim, sutun_sayisi, "--birim") if args.birim else None

    def al(satir, indeks):
        if indeks is None or indeks >= len(satir):
            return ""
        return _hucre(satir[indeks])

    kayitlar = []
    atlanan = []
    uyarilar = []
    gorulen_tel = {}
    gorulen_sicil = {}
    # Raporlama için sütun başlığı = 1. satır numarası
    ilk_no = args.atla + (1 if args.basliksiz else 2)

    for ofset, satir in enumerate(satirlar):
        no = ilk_no + ofset
        ad = al(satir, i_ad)
        ham_tel = al(satir, i_tel)
        ham_tc = al(satir, i_tc)
        sicil = al(satir, i_sicil) if i_sicil is not None else ""
        birim = al(satir, i_birim) if i_birim is not None else ""

        if not ad and not ham_tel and not ham_tc:
            continue  # tamamen boş satır

        try:
            telefon = _telefon_esnetik(ham_tel)
        except ValueError as exc:
            atlanan.append({"satir": no, "ad": ad, "neden": f"telefon: {exc}"})
            continue

        tc_rakam = re.sub(r"\D", "", ham_tc)
        if len(tc_rakam) < 6:
            atlanan.append({"satir": no, "ad": ad, "neden": "TC en az 6 hane değil"})
            continue
        tc6 = tc_rakam[-6:]

        if not ad:
            atlanan.append({"satir": no, "neden": "ad boş"})
            continue
        if not telefon.startswith("5"):
            uyarilar.append(f"satır {no}: telefon 5 ile başlamıyor ({telefon[:2]}…)")

        if telefon in gorulen_tel:
            atlanan.append({
                "satir": no, "ad": ad,
                "neden": f"telefon {no}. satırla aynı (önceki kayıt: {gorulen_tel[telefon]}. satır)",
            })
            continue
        gorulen_tel[telefon] = no

        if sicil:
            if sicil in gorulen_sicil:
                uyarilar.append(
                    f"satır {no}: sicil '{sicil}' daha önce {gorulen_sicil[sicil]}. satırda kullanılmış"
                )
            else:
                gorulen_sicil[sicil] = no

        kayitlar.append({
            "ad": ad,
            "sicil": sicil,
            "birim": birim,
            "telefonHash": kp.tel_hash(telefon),
            "tcSon6Hash": kp.tc_son6_hash(telefon, tc6),
        })

    if not kayitlar:
        sys.exit("Geçerli kayıt üretilemedi. Atlanan satırlara bakın.")

    cikti = {
        "meta": {
            "kaynak": os.path.basename(args.dosya),
            "kayit_sayisi": len(kayitlar),
            "atlanan_sayisi": len(atlanan),
            # TUZ'un kendisi ASLA yazılmaz; yalnız doğrulama için parmak izi
            "tuz_parmak_izi": kp.tel_hash("tuz-kontrol")[:12],
        },
        "kayitlar": kayitlar,
    }
    with io.open(args.cikti, "w", encoding="utf-8") as f:
        json.dump(cikti, f, ensure_ascii=False, indent=1)

    print(f"\n{len(kayitlar)} kayıt yazıldı -> {args.cikti}")
    if atlanan:
        print(f"\nATLANAN {len(atlanan)} satır:")
        for a in atlanan:
            print(f"  satır {a.get('satir')}: {a.get('ad') or '(adsız)'} — {a['neden']}")
    if uyarilar:
        print(f"\nUYARI {len(uyarilar)} adet:")
        for u in uyarilar[:20]:
            print(f"  {u}")
        if len(uyarilar) > 20:
            print(f"  … ve {len(uyarilar) - 20} tane daha")
    print(
        "\nSıradaki adım: ana uygulamada adım 4'teki 'Kadro Yükle' düğmesinden bu\n"
        "dosyayı seçin. Ham TC ve telefon hiçbir zaman yüklenmez — dosyada yalnız\n"
        "tuzlanmış hash'ler var.\n"
    )


if __name__ == "__main__":
    main()
