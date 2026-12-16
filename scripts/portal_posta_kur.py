"""Gmail göndericisini yerel terminalde doğrula ve Secret Manager'a kaydet."""

import getpass
import json
import re
import shutil
import smtplib
import ssl
import subprocess
import sys
import warnings


PROJE = "nobetyap-29acf"
SUNUCU = "smtp.gmail.com"


def kur():
    gcloud = shutil.which("gcloud")
    if not gcloud:
        print("Google Cloud CLI bulunamadı. Kurduktan sonra gcloud auth login ile giriş yapın.")
        return 1
    print(f"{PROJE} için Gmail göndericisi kurulacak. Deneme e-postası gönderilmez.")
    adres = input("Gönderici Gmail adresi > ").strip()
    if not re.fullmatch(r"[a-zA-Z0-9._%+'-]{1,64}@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,63}", adres):
        print("Geçerli bir e-posta adresi girin.")
        return 1
    print("https://myaccount.google.com/apppasswords üzerinden bir uygulama şifresi oluşturun.")
    print("Google hesabınızın normal şifresini girmeyin.")
    with warnings.catch_warnings():
        # Gizli giriş sağlanamadığında getpass'in görünür girişe geçmesini engelle.
        warnings.simplefilter("error", getpass.GetPassWarning)
        parola = getpass.getpass("16 karakterli uygulama şifresi > ").replace(" ", "")
    if not re.fullmatch(r"[A-Za-z0-9]{16}", parola):
        print("Uygulama şifresi 16 karakter olmalı.")
        return 1
    try:
        with smtplib.SMTP_SSL(SUNUCU, 465, timeout=12, context=ssl.create_default_context()) as smtp:
            smtp.login(adres, parola)
    except smtplib.SMTPAuthenticationError:
        print("Google girişi reddetti. Gönderici adresini ve uygulama şifresini kontrol edin.")
        return 1
    except (OSError, smtplib.SMTPException):
        print("Gmail ile güvenli bağlantı kurulamadı. Gönderici ayarı değiştirilmedi.")
        return 1
    if input(f"Giriş doğrulandı. {PROJE} için yeni PORTAL_SMTP sürümü kaydedilsin mi? [e/H] ").strip().lower() != "e":
        print("Gönderici ayarı değiştirilmedi.")
        return 0
    ayar = {"host": SUNUCU, "port": 465, "username": adres, "from": adres, "password": parola}
    try:
        subprocess.run(
            [gcloud, "secrets", "versions", "add", "PORTAL_SMTP", "--data-file=-",
             f"--project={PROJE}", "--quiet", "--no-log-http", "--verbosity=error"],
            input=json.dumps(ayar).encode("utf-8"), stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, check=True, timeout=60,
        )
    except (OSError, subprocess.SubprocessError):
        print("Kayıt doğrulanamadı. gcloud oturumunu, proje yetkisini ve Secret Manager sürümlerini kontrol edin.")
        return 1
    print("Gönderici kaydedildi. Etkinleştirmek için proje dizininde şu komutu çalıştırın.")
    print(f"firebase deploy --only functions:kadro_dogrula --project {PROJE}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(kur())
    except (EOFError, KeyboardInterrupt, getpass.GetPassWarning):
        sys.exit("Giriş iptal edildi. Kurulumu kendi terminalinizde çalıştırın.")
