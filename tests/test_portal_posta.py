import json
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "functions"))
import portal_posta as pp


class PostaTest(unittest.TestCase):
    def setUp(self):
        self.ayar = dict(host="smtp.example.org", port=587, username="test", password="test")
        self.ayar["from"] = "noreply@example.org"
        self.smtp = self.enterContext(patch.object(pp.smtplib, "SMTP"))
        self.ssl = self.enterContext(patch.object(pp.smtplib, "SMTP_SSL"))
        self.enterContext(patch.dict(os.environ, {"PORTAL_SMTP": json.dumps(self.ayar)}))

    def test_gecersiz_ayar_ve_adresle_baglanmaz(self):
        self.assertFalse(pp.kod_gonder("a@example.org\nBcc: b@example.org", "12345678", "dogrula"))
        for ayar in ["", "{}", "[]", json.dumps(dict(self.ayar, port=25))]:
            os.environ["PORTAL_SMTP"] = ayar
            self.assertFalse(pp.posta_hazir())
            self.assertFalse(pp.kod_gonder("a@example.org", "12345678", "dogrula"))
        self.smtp.assert_not_called()
        self.ssl.assert_not_called()

    def test_dogrulama_starttls_sonrasi_tek_alici(self):
        smtp = self.smtp.return_value
        smtp.send_message.return_value = {}
        self.assertTrue(pp.kod_gonder("a@example.org", "00123456", "dogrula"))
        self.assertEqual([x[0] for x in smtp.method_calls], ["starttls", "login", "send_message"])
        self.assertEqual(smtp.send_message.call_args.kwargs["to_addrs"], ["a@example.org"])
        icerik = smtp.send_message.call_args.args[0].get_content()
        self.assertIn("00123456", icerik)
        self.assertNotIn("sifirla", icerik)

    def test_sifirlama_tls_ve_kodsuz_baglanti(self):
        os.environ["PORTAL_SMTP"] = json.dumps(dict(self.ayar, port=465))
        self.ssl.return_value.send_message.return_value = {}
        self.assertTrue(pp.kod_gonder("b@example.org", "12345678", "sifirla"))
        mesaj = self.ssl.return_value.send_message.call_args.args[0]
        self.assertIn("12345678", mesaj.get_content())
        self.assertIn("mazeret.html?hesap=sifirla\n", mesaj.get_content())
        self.assertNotIn("12345678", mesaj["Subject"])
        self.assertNotIn("b@example.org", mesaj.get_content())

    def test_hata_gunlugunde_adres_ve_kod_yok(self):
        self.smtp.return_value.login.side_effect = OSError("hassas@example.org 12345678")
        with self.assertLogs("portal_posta") as log:
            self.assertFalse(pp.kod_gonder("hassas@example.org", "12345678", "dogrula"))
        self.assertNotIn("hassas", str(log.output))
        self.assertNotIn("12345678", str(log.output))
