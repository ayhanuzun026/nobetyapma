"""Mazeret defterini ve personel notlarını Excel'e aktarır."""

from calendar import monthrange
from io import BytesIO

from openpyxl import Workbook
from openpyxl.formatting.rule import FormulaRule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation
from openpyxl.worksheet.page import PageMargins


_AYLAR = ("", "Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran",
          "Temmuz", "Ağustos", "Eylül", "Ekim", "Kasım", "Aralık")
_GUNLER = ("Pzt", "Sal", "Çar", "Per", "Cum", "Cmt", "Paz")
_TURLER = {"mazeret": "MZ", "yillik": "Yİ", "nobetizni": "Nİ"}
_TUR_ADLARI = {"mazeret": "Mazeret", "yillik": "Yıllık izin", "nobetizni": "Nöbet izni"}
_DURUM_ADLARI = {"onaylandi": "Kabul edildi", "bekliyor": "Onay bekliyor", "reddedildi": "Reddedildi"}
_KODLAR = {"MZ": ("FFEDB0", "794000"), "Yİ": ("B4EFE2", "075A50"), "Nİ": ("FFBC80", "773107")}
_LACIVERT = "173550"
_BEYAZ = "FFFFFF"
_HAFTA_SONU = "E9E7F7"


def _isaretler(kisi, gun_sayisi):
    sonuc = {}
    for tur, kod in _TURLER.items():
        for gun in kisi.get(tur, []):
            if type(gun) is not int or not 1 <= gun <= gun_sayisi:
                raise ValueError("Defterde seçilen ayın dışında bir gün var.")
            if gun in sonuc and sonuc[gun] != kod:
                raise ValueError("Bir kişiye aynı gün için farklı işaretler girilemez.")
            sonuc[gun] = kod
    return sonuc


def _gun_ozeti(gunler):
    gunler = sorted(set(gunler))
    araliklar = []
    for i, bas in enumerate(gunler):
        if i and bas == gunler[i - 1] + 1:
            continue
        son = bas
        while son + 1 in gunler:
            son += 1
        araliklar.append(str(bas) if bas == son else f"{bas}–{son}")
    return ", ".join(araliklar)


def _not_sayfasi(wb, yil, ay, notlar):
    ws = wb.create_sheet("Personel notları")
    ws.sheet_view.showGridLines = False
    ws.sheet_view.zoomScale = 90
    ws.freeze_panes = "A5"
    ws.column_dimensions["A"].width = 28
    ws.column_dimensions["B"].width = 18
    ws.column_dimensions["C"].width = 22
    ws.column_dimensions["D"].width = 15
    ws.column_dimensions["E"].width = 18
    ws.column_dimensions["F"].width = 72
    ince = Side(style="thin", color="D6E0E9")
    kenar = Border(bottom=ince, right=ince)
    baslik_dolgu = PatternFill("solid", fgColor=_LACIVERT)
    acik_dolgu = PatternFill("solid", fgColor="F3F7FA")
    baslik_font = Font(name="Calibri", color=_BEYAZ, bold=True, size=11)
    govde_font = Font(name="Calibri", color=_LACIVERT, size=10)
    merkez = Alignment(horizontal="center", vertical="center", wrap_text=True)
    sol = Alignment(horizontal="left", vertical="top", wrap_text=True)

    ws.merge_cells("A1:F1")
    ws["A1"] = f"{_AYLAR[ay]} {yil} · Personel notları"
    ws["A1"].fill = baslik_dolgu
    ws["A1"].font = Font(name="Calibri", color=_BEYAZ, bold=True, size=16)
    ws["A1"].alignment = Alignment(horizontal="left", vertical="center")
    ws.row_dimensions[1].height = 28
    ws.merge_cells("A2:F2")
    ws["A2"] = "Personelin bildirim sırasında yöneticiye ilettiği notlar."
    ws["A2"].font = Font(name="Calibri", color="334155", italic=True, size=10)
    ws["A2"].alignment = sol
    headers = ("Personel", "Bildirim türü", "Günler", "Durum", "Referans", "Personel notu")
    for col, value in enumerate(headers, 1):
        hucre = ws.cell(4, col, value)
        hucre.fill, hucre.font, hucre.alignment, hucre.border = baslik_dolgu, baslik_font, merkez, kenar
    ws.row_dimensions[4].height = 24
    for row, notu in enumerate(notlar or [], 5):
        values = (
            str(notu.get("ad") or ""),
            _TUR_ADLARI.get(notu.get("tur"), str(notu.get("tur") or "")) if notu.get("gunler") else "Personel notu",
            _gun_ozeti(notu.get("gunler") or []) or "Gün seçilmedi",
            _DURUM_ADLARI.get(notu.get("durum"), str(notu.get("durum") or "")),
            str(notu.get("referans") or ""),
            str(notu.get("not") or ""),
        )
        ws.row_dimensions[row].height = 34
        for col, value in enumerate(values, 1):
            hucre = ws.cell(row, col, value)
            hucre.data_type = "s"
            hucre.font = govde_font
            hucre.fill = acik_dolgu if row % 2 else PatternFill("solid", fgColor=_BEYAZ)
            hucre.alignment = sol if col in (1, 6) else merkez
            hucre.border = kenar
    if not notlar:
        ws.merge_cells("A5:F5")
        ws["A5"] = "Bu ay için personel notu bulunmuyor."
        ws["A5"].font = govde_font
        ws["A5"].alignment = sol
    son_satir = max(5, 4 + len(notlar or []))
    if notlar:
        ws.auto_filter.ref = f"A4:F{son_satir}"
    ws.page_setup.orientation = "landscape"
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.print_title_rows = "1:4"
    ws.print_area = f"A1:F{son_satir}"
    ws.page_margins = PageMargins(left=.3, right=.3, top=.4, bottom=.45, header=.15, footer=.2)
    ws.oddFooter.left.text = f"{_AYLAR[ay]} {yil} · Personel notları"
    ws.oddFooter.right.text = "&P / &N"


def defter_excel(yil: int, ay: int, satirlar: list[dict], notlar: list[dict] | None = None) -> bytes:
    """Ad, izin işaretleri ve isteğe bağlı personel notlarıyla Excel üretir."""
    ilk_gun, gun_sayisi = monthrange(yil, ay)
    donem = f"{_AYLAR[ay]} {yil}"
    wb = Workbook()
    ws = wb.active
    ws.title = "Mazeret defteri"
    baslik = "Mazeret, yıllık izin ve nöbet izni defteri"
    wb.properties.title = f"{donem} · {baslik}"
    wb.properties.creator = "Nöbet Yap"
    ws.sheet_view.showGridLines = False
    ws.sheet_view.zoomScale = 85
    ws.freeze_panes = "B6"
    ws.column_dimensions["A"].width = 32
    son_gun = get_column_letter(gun_sayisi + 1)
    ilk_toplam = gun_sayisi + 2
    son_sutun = ilk_toplam + len(_KODLAR)
    son_kisi = 5 + (len(satirlar) or 60)
    hafta_sonu = set()
    cizgi = Side(style="thin", color="D6E0E9")
    kenar = Border(bottom=cizgi, right=cizgi)
    merkez = Alignment(horizontal="center", vertical="center")
    sol = Alignment(horizontal="left", vertical="center", indent=1, shrink_to_fit=True)
    dolgular = {}
    yazilar = {}

    def hucre(r, c, deger, zemin, renk=_LACIVERT, *, kalin=False, boyut=10, bitis=None):
        if bitis:
            ws.merge_cells(start_row=r, end_row=r, start_column=c, end_column=bitis)
        h = ws.cell(r, c, deger)
        if zemin not in dolgular:
            dolgular[zemin] = PatternFill("solid", fgColor=zemin)
        stil = renk, kalin, boyut
        if stil not in yazilar:
            yazilar[stil] = Font(name="Calibri", color=renk, bold=kalin, size=boyut)
        h.fill, h.font = dolgular[zemin], yazilar[stil]
        h.alignment = sol if c == 1 else merkez
        if r >= 4:
            h.border = kenar
        return h

    for r, boy in enumerate((34, 24, 5, 18, 22), 1):
        ws.row_dimensions[r].height = boy
    hucre(1, 1, baslik, _LACIVERT, _BEYAZ, kalin=True, boyut=16, bitis=20)
    hucre(1, 21, donem, "0E625F", _BEYAZ, kalin=True, boyut=15, bitis=son_sutun)
    hucre(2, 1, "Gün hücresinden MZ, Yİ veya Nİ seçin.", "EDF3F7", bitis=8)
    hucre(2, 9, "MZ   ·   Mazeret", *_KODLAR["MZ"], kalin=True, bitis=14)
    hucre(2, 15, "Yİ   ·   Yıllık izin", *_KODLAR["Yİ"], kalin=True, bitis=20)
    hucre(2, 21, "Nİ   ·   Nöbet izni", *_KODLAR["Nİ"], kalin=True, bitis=26)
    hucre(2, 27, "Hafta sonu", _HAFTA_SONU, "4C417C", kalin=True, bitis=son_sutun)
    # Çalışma Listesi ile aynı koordinatlar. İçe aktarıcı A5 ile B5:C5'i birlikte arar.
    hucre(4, 1, "PERSONEL", _LACIVERT, _BEYAZ, kalin=True, boyut=9)
    hucre(5, 1, "Ad Soyad", _LACIVERT, _BEYAZ, kalin=True, boyut=11)
    for gun in range(1, gun_sayisi + 1):
        haftanin_gunu = (ilk_gun + gun - 1) % 7
        if haftanin_gunu >= 5:
            hafta_sonu.add(gun)
        zemin = "594F85" if gun in hafta_sonu else "2C516B"
        ws.column_dimensions[get_column_letter(gun + 1)].width = 5.2
        hucre(4, gun + 1, _GUNLER[haftanin_gunu], zemin, _BEYAZ, kalin=True, boyut=9)
        hucre(5, gun + 1, gun, zemin, _BEYAZ, kalin=True, boyut=11)
    hucre(4, ilk_toplam, "Toplam gün", _LACIVERT, _BEYAZ, kalin=True, bitis=son_sutun)
    for c, kod in enumerate((*_KODLAR, "Tümü"), ilk_toplam):
        ws.column_dimensions[get_column_letter(c)].width = 7
        hucre(5, c, kod, *_KODLAR.get(kod, (_LACIVERT, _BEYAZ)), kalin=True)

    for r in range(6, son_kisi + 1):
        kisi = satirlar[r - 6] if satirlar else {}
        isaretler = _isaretler(kisi, gun_sayisi)
        ws.row_dimensions[r].height = 21
        zemin = _BEYAZ if r % 2 == 0 else "F3F7FA"
        ad = hucre(r, 1, kisi.get("ad"), zemin, kalin=True)
        # Excel'in = ile başlayan adları dahi formül olarak çalıştırmasını engelle.
        ad.data_type = "s"
        for gun in range(1, gun_sayisi + 1):
            kod = isaretler.get(gun)
            fon = _HAFTA_SONU if gun in hafta_sonu else zemin
            hucre(r, gun + 1, kod, *_KODLAR.get(kod, (fon, _LACIVERT)), kalin=True)
        for c, kod in enumerate(_KODLAR, ilk_toplam):
            hucre(r, c, f'=COUNTIF(B{r}:{son_gun}{r},"{kod}")', "EDF3F7",
                  _KODLAR[kod][1], kalin=True).number_format = "0;-0;;@"
        hucre(r, son_sutun, f"=SUM({get_column_letter(ilk_toplam)}{r}:{get_column_letter(son_sutun - 1)}{r})",
              "DAE6EE", kalin=True).number_format = "0;-0;;@"

    for r, kod in enumerate((*_KODLAR, None), son_kisi + 1):
        ws.row_dimensions[r].height = 22
        stil = _KODLAR.get(kod, (_LACIVERT, _BEYAZ))
        hucre(r, 1, f"{kod} toplamı" if kod else "Günlük toplam", *stil, kalin=True)
        for c in range(2, ilk_toplam):
            harf = get_column_letter(c)
            form = (f'=COUNTIF({harf}6:{harf}{son_kisi},"{kod}")' if kod
                    else f"=SUM({harf}{son_kisi + 1}:{harf}{r - 1})")
            hucre(r, c, form, *stil, kalin=True)
        toplam = hucre(r, ilk_toplam, f"=SUM(B{r}:{son_gun}{r})", *stil, kalin=True, bitis=son_sutun)
        toplam.number_format = '0" kişi-gün"'

    alan = f"B6:{son_gun}{son_kisi}"
    secim = DataValidation(type="list", formula1=f'"{",".join(_KODLAR)}"', allow_blank=True, showErrorMessage=True)
    secim.errorTitle = "Geçersiz işaret"
    secim.error = "MZ, Yİ veya Nİ seçin. Kayıt yoksa hücreyi boş bırakın."
    ws.add_data_validation(secim)
    secim.add(alan)
    # Kullanıcı seçim yaptığında veya bir işareti sildiğinde renkleri de yenile.
    for kod, (fon, renk) in _KODLAR.items():
        ws.conditional_formatting.add(alan, FormulaRule(
            formula=[f'B6="{kod}"'], fill=dolgular[fon], font=Font(color=renk, bold=True)))
    for kural, fon in (('AND(B6="",OR(B$4="Cmt",B$4="Paz"))', _HAFTA_SONU),
                       ('AND(B6="",MOD(ROW(),2)=1)', "F3F7FA"), ('B6=""', _BEYAZ)):
        ws.conditional_formatting.add(alan, FormulaRule(
            formula=[kural], fill=PatternFill("solid", fgColor=fon), stopIfTrue=True))

    ws.page_setup.orientation = "landscape"
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.print_title_rows = "1:5"
    ws.print_area = f"A1:{get_column_letter(son_sutun)}{son_kisi + len(_KODLAR) + 1}"
    ws.print_options.horizontalCentered = True
    ws.page_margins = PageMargins(left=.25, right=.25, top=.35, bottom=.45, header=.15, footer=.2)
    ws.oddFooter.left.text = donem
    ws.oddFooter.right.text = "&P / &N"
    _not_sayfasi(wb, yil, ay, notlar)
    cikti = BytesIO()
    wb.save(cikti)
    return cikti.getvalue()
