import io
import json
import unittest
from unittest.mock import patch

from scripts import portal_posta_kur as kurulum


class PostaKurTest(unittest.TestCase):
    def setUp(self):
        self.adres = "test@example.org"
        self.parola = "abcd efgh ijkl mnop"
        self.cikti = self.enterContext(patch("sys.stdout", new_callable=io.StringIO))
        self.enterContext(patch.object(kurulum.shutil, "which", return_value="gcloud"))
        self.girdi = self.enterContext(patch("builtins.input", side_effect=[self.adres, "e"]))
        self.gizli = self.enterContext(patch.object(kurulum.getpass, "getpass", return_value=self.parola))
        self.ssl = self.enterContext(patch.object(kurulum.smtplib, "SMTP_SSL"))
        self.smtp = self.ssl.return_value.__enter__.return_value
        self.kaydet = self.enterContext(patch.object(kurulum.subprocess, "run"))

    def test_sadece_dogrulanan_parola_stdin_ile_yazilir(self):
        self.assertEqual(kurulum.kur(), 0)
        parola = self.parola.replace(" ", "")
        self.assertEqual(self.ssl.call_args.args, ("smtp.gmail.com", 465))
        self.smtp.login.assert_called_once_with(self.adres, parola)
        self.smtp.send_message.assert_not_called()
        self.kaydet.assert_called_once()
        komut = self.kaydet.call_args.args[0]
        self.assertIn("--data-file=-", komut)
        self.assertIn("--no-log-http", komut)
        self.assertIn("--project=nobetyap-29acf", komut)
        self.assertNotIn(parola, str(komut) + self.cikti.getvalue())
        self.assertEqual(json.loads(self.kaydet.call_args.kwargs["input"]), {
            "host": "smtp.gmail.com", "port": 465, "from": self.adres,
            "username": self.adres, "password": parola,
        })

    def test_onay_yoksa_ayar_degismez(self):
        self.girdi.side_effect = [self.adres, ""]
        self.assertEqual(kurulum.kur(), 0)
        self.kaydet.assert_not_called()

    def test_giris_hatasinda_ayar_degismez_ve_hata_metni_yazilmaz(self):
        self.smtp.login.side_effect = kurulum.smtplib.SMTPAuthenticationError(535, b"private-data")
        self.assertEqual(kurulum.kur(), 1)
        self.kaydet.assert_not_called()
        self.assertNotIn("private-data", self.cikti.getvalue())

    def test_gecersiz_parolayla_baglanmaz(self):
        self.gizli.return_value = "kisa"
        self.assertEqual(kurulum.kur(), 1)
        self.ssl.assert_not_called()
        self.kaydet.assert_not_called()
