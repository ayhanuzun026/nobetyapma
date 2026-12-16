"""Mazeret portalı için TLS üzerinden tek kullanımlık kod gönderimi."""

import json
import logging
import os
import re
import smtplib
import ssl
from email.message import EmailMessage


_ADRES = re.compile(r"[^@,\s<>;:]+@[^@,\s<>;:]+\.[^@,\s<>;:]+")
_PORTAL = "https://nobetyap-29acf.web.app/mazeret.html"


def _ayar():
    try:
        veri = json.loads(os.getenv("PORTAL_SMTP", "{}"))
    except ValueError:
        return None
    if not isinstance(veri, dict) or veri.get("port") not in (465, 587):
        return None
    if not all(isinstance(veri.get(k), str) and veri[k].strip()
               for k in ("host", "username", "password", "from")):
        return None
    if not _ADRES.fullmatch(veri["from"]) or not re.fullmatch(r"[a-zA-Z0-9.-]+", veri["host"]):
        return None
    return veri


def posta_hazir() -> bool:
    return _ayar() is not None


def kod_gonder(eposta: str, kod: str, amac: str) -> bool:
    ayar = _ayar()
    if (not ayar or not _ADRES.fullmatch(eposta) or not re.fullmatch(r"[0-9]{8}", kod)
            or amac not in ("dogrula", "sifirla")):
        return False
    dogrula = amac == "dogrula"
    mesaj = EmailMessage()
    mesaj["From"] = ayar["from"]
    mesaj["To"] = eposta
    mesaj["Subject"] = "Nöbet Robotu · " + ("E-posta doğrulama" if dogrula else "Şifre yenileme")
    yonlendirme = ("Portaldaki e-posta doğrulama alanına bu kodu girin." if dogrula else
                   f"Yeni şifre belirlemek için bu sayfada telefon numaranızı ve kodu girin.\n{_PORTAL}?hesap=sifirla")
    mesaj.set_content(f"Tek kullanımlık kodunuz {kod}\n\n{yonlendirme}\n\n"
                      "Kod 15 dakika geçerlidir. Kimseyle paylaşmayın.\n"
                      "Bu işlemi siz başlatmadıysanız mesajı dikkate almayın.")
    try:
        tls = ssl.create_default_context()
        if ayar["port"] == 465:
            smtp = smtplib.SMTP_SSL(ayar["host"], 465, timeout=8, context=tls)
        else:
            smtp = smtplib.SMTP(ayar["host"], 587, timeout=8)
        with smtp:
            if ayar["port"] == 587:
                smtp.starttls(context=tls)
            smtp.login(ayar["username"], ayar["password"])
            return not smtp.send_message(mesaj, from_addr=ayar["from"], to_addrs=[eposta])
    except (OSError, ValueError, smtplib.SMTPException) as exc:
        # SMTP yanıtları adres veya ileti içerebildiğinden yalnız hata türü kaydedilir.
        logging.getLogger(__name__).warning("Portal e-postası iletilemedi (%s)", type(exc).__name__)
        return False
