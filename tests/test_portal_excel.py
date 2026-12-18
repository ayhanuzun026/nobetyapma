"""Mazeret defterinin düzenini, işaretlerini ve dışa aktarılan alanları denetler."""

import sys
import unittest
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

from openpyxl import load_workbook

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "functions"))

from portal_excel import defter_excel


class PortalExcelTest(unittest.TestCase):
    def test_ekim_duzeni_ve_toplamlar(self):
        belge = defter_excel(2026, 10, [
            {"ad": "Ada Örnek", "mazeret": [1, 1, 31], "yillik": [2]},
            {"ad": "Işıl Örnek", "mazeret": [], "yillik": [3, 4], "nobetizni": [10, 10, 31]},
        ])
        wb = load_workbook(BytesIO(belge))
        self.assertEqual([ws.title for ws in wb.worksheets], ["Mazeret defteri", "Personel notları"])
        ws = wb.active
        self.assertEqual(ws["U1"].value, "Ekim 2026")
        self.assertEqual([c.value for c in ws[5]], ["Ad Soyad", *range(1, 32), "MZ", "Yİ", "Nİ", "Tümü"])
        self.assertEqual([c.value for c in ws[6][:4]], ["Ada Örnek", "MZ", "Yİ", None])
        self.assertEqual(ws["AF6"].value, "MZ")
        self.assertEqual(ws["A7"].value, "Işıl Örnek")
        self.assertEqual([c.value for c in ws[7][1:32]].count("Nİ"), 2)
        self.assertEqual(ws["AF7"].value, "Nİ")
        self.assertIn("Nöbet izni", ws["U2"].value)
        for adres in ("U2", "AI5", "K7", "AF7", "A10"):
            self.assertEqual(ws[adres].fill.fgColor.rgb[-6:], "FFBC80")
        self.assertEqual([c.value for c in ws[4][1:5]], ["Per", "Cum", "Cmt", "Paz"])
        self.assertEqual(ws["D6"].fill.fgColor.rgb, ws["E6"].fill.fgColor.rgb)
        self.assertEqual(len({ws[k].fill.fgColor.rgb for k in ("B6", "C6", "D6", "F6")}), 4)
        self.assertEqual(ws["AG6"].value, '=COUNTIF(B6:AF6,"MZ")')
        self.assertEqual(ws["AH6"].value, '=COUNTIF(B6:AF6,"Yİ")')
        self.assertEqual(ws["AI6"].value, '=COUNTIF(B6:AF6,"Nİ")')
        self.assertEqual(ws["AJ6"].value, "=SUM(AG6:AI6)")
        self.assertEqual(ws["B8"].value, '=COUNTIF(B6:B7,"MZ")')
        self.assertEqual(ws["AF9"].value, '=COUNTIF(AF6:AF7,"Yİ")')
        self.assertEqual(ws["AF10"].value, '=COUNTIF(AF6:AF7,"Nİ")')
        self.assertEqual(ws["B11"].value, "=SUM(B8:B10)")
        self.assertEqual(ws["AG10"].value, "=SUM(B10:AF10)")
        self.assertEqual(ws["AG11"].value, "=SUM(B11:AF11)")

    def test_bos_sablon_duzenlenebilir_ve_yazdirilabilir(self):
        ws = load_workbook(BytesIO(defter_excel(2026, 10, []))).active
        self.assertTrue(all(c.value is None for row in ws["A6:AF65"] for c in row))
        self.assertEqual(ws["AF66"].value, '=COUNTIF(AF6:AF65,"MZ")')
        secim, = ws.data_validations.dataValidation
        self.assertEqual(str(secim.sqref), "B6:AF65")
        self.assertEqual(secim.formula1, '"MZ,Yİ,Nİ"')
        self.assertTrue(secim.allow_blank and secim.showErrorMessage)
        kurallar = {k.formula[0]: k for k in ws.conditional_formatting["B6:AF65"]}
        self.assertEqual(kurallar['B6="Nİ"'].dxf.fill.fgColor.rgb[-6:], "FFBC80")
        self.assertEqual(ws.freeze_panes, "B6")
        self.assertEqual(ws.print_title_rows, "$1:$5")
        self.assertIn("$A$1:$AJ$69", ws.print_area)
        self.assertEqual(ws.page_setup.orientation, "landscape")
        self.assertTrue(ws.sheet_properties.pageSetUpPr.fitToPage)
        self.assertEqual((ws.page_setup.fitToWidth, ws.page_setup.fitToHeight), (1, 0))

    def test_subat_ve_otuz_gunluk_ay(self):
        for yil, ay, son in ((2026, 2, 28), (2028, 2, 29), (2026, 4, 30)):
            with self.subTest(yil=yil, ay=ay):
                veri = [{"ad": "Ada Örnek", "mazeret": [], "yillik": [son], "nobetizni": [son - 1]}]
                ws = load_workbook(BytesIO(defter_excel(yil, ay, veri))).active
                self.assertEqual(ws.cell(5, son + 1).value, son)
                self.assertEqual(ws.cell(6, son).value, "Nİ")
                self.assertEqual(ws.cell(6, son + 1).value, "Yİ")
                self.assertEqual(ws.cell(5, son + 2).value, "MZ")

    def test_gecersiz_ve_cakisan_gunleri_sessizce_atlamaz(self):
        for gun in (0, 29, -1, True, 2.5, "12", 8):
            with self.subTest(gun=gun), self.assertRaises(ValueError):
                defter_excel(2026, 2, [{"ad": "Ada Örnek", "mazeret": [gun], "yillik": [8]}])
        for tur in ("mazeret", "yillik"):
            with self.subTest(tur=tur), self.assertRaises(ValueError):
                defter_excel(2026, 2, [{"ad": "Ada Örnek", tur: [3, 7], "nobetizni": [7]}])

    def test_kimlik_ve_not_yok_adlar_sadece_metin(self):
        adlar = ["=1+2", "+1", "-2", "@Deneme", "#REF!"]
        belge = defter_excel(2026, 10, [
            {"ad": ad, "mazeret": [], "yillik": [], "nobetizni": [3], "sicil": "SCL007", "not": "GizliNot",
             "telefon": "5550000000", "kadroDocId": "ozelAnahtar", "birim": "GizliBirim"}
            for ad in adlar
        ])
        with ZipFile(BytesIO(belge)) as zip_dosya:
            icerik = b"".join(zip_dosya.read(k) for k in zip_dosya.namelist())
            for ozel in (b"SCL007", b"GizliNot", b"5550000000", b"ozelAnahtar", b"GizliBirim"):
                self.assertNotIn(ozel, icerik)
        ws = load_workbook(BytesIO(belge)).active
        for i, ad in enumerate(adlar, 6):
            self.assertEqual(ws.cell(i, 1).value, ad)
            self.assertEqual(ws.cell(i, 1).data_type, "s")
            self.assertIsNone(ws.cell(i, 1).hyperlink)

    def test_personel_notlari_ikinci_sayfada_yazdirilir(self):
        belge = defter_excel(2026, 10, [
            {"ad": "Ada Örnek", "mazeret": [1], "yillik": [], "nobetizni": []},
        ], [{"ad": "Ada Örnek", "tur": "mazeret", "gunler": [1, 2, 3],
             "durum": "onaylandi", "referans": "MZT123", "not": "Geç kalacağım."}])
        wb = load_workbook(BytesIO(belge))
        ws = wb["Personel notları"]
        self.assertEqual([ws.cell(4, c).value for c in range(1, 7)],
                         ["Personel", "Bildirim türü", "Günler", "Durum", "Referans", "Personel notu"])
        self.assertEqual([ws.cell(5, c).value for c in range(1, 7)],
                         ["Ada Örnek", "Mazeret", "1–3", "Kabul edildi", "MZT123", "Geç kalacağım."])
        self.assertEqual(ws.freeze_panes, "A5")
        # openpyxl exposes the worksheet-qualified absolute print range.
        self.assertTrue(str(ws.print_area).endswith("$A$1:$F$5"))


if __name__ == "__main__":
    unittest.main()
