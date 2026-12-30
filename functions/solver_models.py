"""
Solver veri modelleri ve ağırlık sabitleri.
Tüm solver modülleri tarafından paylaşılan dataclass'lar burada tanımlıdır.
"""

from dataclasses import asdict, dataclass, field
import re
from typing import Any, Dict, List, Optional, Set, Union


# ============================================
# AĞIRLIK SABİTLERİ
# ============================================

WEIGHT_GOREV_KOTA = 1000
WEIGHT_GUN_TIPI = 500
WEIGHT_YILLIK = 400    # Yıllık dengeleme (geçmiş ay eksiklerini eşitle)
WEIGHT_HOMOJEN = 300   # Nöbetleri ay geneline yayma
WEIGHT_MAX_ARA = 1200  # 112: iki nöbet arası sabit üst sınır (soft, kör-hard değil)
WEIGHT_MESAI_MIN = 50_000  # 112: mesai borcu min nöbeti (soft — arz yetmezse açık raporlanır)
WEIGHT_IZIN_YERLESIM = 400  # 112: yıllık izin öncesi boşluk / sonrası ilk iş günü tercihi
WEIGHT_PANIK = 250     # Sıkışık kişilere öncelik
WEIGHT_TOPLAM = 100
WEIGHT_BIRLIKTE = 50


# ============================================
# DATACLASS'LAR
# ============================================

@dataclass
class SolverPersonel:
    id: int
    ad: str
    mazeret_gunleri: Set[int] = field(default_factory=set)
    # Gün -> izin türü ("izin"/"egitim"/"rapor"/"nobet_izni"/"mazeret").
    # mazeret_gunleri'nin türlü kırılımı; madde 2 (mesai-borcu) + madde 5
    # (izin yerleşimi) tüketir. Boş = tür bilgisi yok (geriye uyumlu).
    izin_turleri: Dict[int, str] = field(default_factory=dict)
    kisitli_gorev: Optional[str] = None
    tasma_gorevi: Optional[str] = None
    yetkili_gorevler: Set[str] = field(default_factory=set)
    is_yuku_katsayisi: float = 1.0
    min_nobet: int = 0
    max_nobet: Optional[int] = None
    esitlemeden_muaf: bool = False
    adalet_grubu: str = "normal"
    gecmis_veri_durumu: str = "bilinmiyor"
    hedef_tipler: Dict[str, int] = field(default_factory=dict)
    gorev_kotalari: Dict[str, int] = field(default_factory=dict)
    musait_gunler: Set[int] = field(default_factory=set)
    musait_tipler: Dict[str, int] = field(default_factory=dict)
    yillik_gerceklesen: Dict[str, int] = field(default_factory=dict)
    gecmis_gorevler: Dict[str, int] = field(default_factory=dict)
    gecmis_donem: Dict[str, Any] = field(default_factory=dict)
    # Kısıtlı görevlerin kişi bazında gün tipi üst sınırları.
    # Örnek: {"AMATEM": {"hici": 2, "cum": 1, ...}}
    gorev_gun_tipi_dagilimlari: Dict[str, Dict[str, int]] = field(default_factory=dict)
    kisitli_exclusive: bool = False
    # Kısıtlar ekranında seçilen aylık toplam. Manuel ve taşma nöbetleri dahildir.
    kisit_nobet_sayisi: Optional[tuple[int, int]] = None
    # Her yedek görev kendi sayılır. Aynı kişinin diğer görevlerini sınırlamaz.
    yedek_sinirlari: Dict[str, tuple[int, int]] = field(default_factory=dict)
    ikinci_tasma_gorevi: Optional[str] = None
    # None = kapalı. Boş tuple = görev fark etmez. Diğerleri tercih sırasındaki roller.
    ekip_destegi: Optional[tuple[str, ...]] = None
    # Son 12 aydaki kayıtların ağırlıklı 5+ nöbet yüzdesi. None = veri yok.
    besinci_nobet_yuku: Optional[int] = None
    # Eşit yüzdelerde son 5+ nöbetli aydan beri geçen süre (1–12 ay).
    son_besinci_nobet_ay_farki: Optional[int] = None
    # Takvim günü ile tatil nedeniyle değişebilen saat tipi birbirinden ayrı.
    ayin_ilk_hafta_gunu: Optional[int] = None  # Pazartesi = 0
    # İçinde bulunulan ayın 1. gününe göre önceki ayın son iki günü -1 ve 0.
    # Bunlar bu ayın izin, mazeret, görev veya saat toplamlarına eklenmez.
    onceki_ay_nobetleri: Set[int] = field(default_factory=set)
    # Sıfır ise kişi uyarlamaya dahil değildir. Pozitif değer aynı görevdeki
    # tüm adayların paylaşacağı toplam hak, kişi başına en çok bir nöbet.
    aylik_alt_sinir_payi: int = 0

    def etkin_nobet_araligi(self):
        if not self.aylik_alt_sinir_payi:
            return self.kisit_nobet_sayisi
        alt, ust = self.kisit_nobet_sayisi
        return (alt - 1, ust)

    def ay_basi_dinlenmede(self, gun: int, ara_gun: int) -> bool:
        return bool(self.onceki_ay_nobetleri) and gun - max(self.onceki_ay_nobetleri) <= ara_gun

    def gun_musait(self, gun: int, ara_gun: int, mazeret_onayli: bool = False) -> bool:
        """Mazeret onayı ay sınırındaki dinlenme zorunluluğunu kaldırmaz."""
        return (mazeret_onayli or gun not in self.mazeret_gunleri) and not self.ay_basi_dinlenmede(gun, ara_gun)


def aylik_alt_sinir_kisitlari(model, personeller, toplamlar):
    """Aylık uyarlamada bir kişinin fazlası diğerinin eksiğini örtemez."""
    gruplar = {}
    for p in personeller:
        if not p.aylik_alt_sinir_payi:
            continue
        eksik = model.NewBoolVar(f'aylik_alt_sinir_eksik_{p.id}')
        model.Add(toplamlar[p.id] + eksik >= p.kisit_nobet_sayisi[0])
        gruplar.setdefault((p.kisitli_gorev, p.aylik_alt_sinir_payi), []).append(eksik)
    for (_, pay), eksikler in gruplar.items():
        model.Add(sum(eksikler) <= pay)


def kisit_nobet_araligi(kisit):
    """Gün tipi vermeden belirlenen kesin sayıyı veya kapalı aralığı doğrula."""
    if not isinstance(kisit, dict) or kisit.get("nobetSayisi") is None:
        return None
    sayi = kisit["nobetSayisi"]
    if (not isinstance(sayi, dict) or set(sayi) != {"min", "max"}
            or any(type(n) is not int for n in sayi.values())
            or not 1 <= sayi["min"] <= sayi["max"] <= 31):
        raise ValueError("Nöbet sayısı 1 ile 31 arasında tam sayı olmalı. Üst sınır alt sınırdan küçük olamaz.")
    if kisit.get("gunTipiDagilimi") is not None:
        raise ValueError("Nöbet sayısı ile gün tipi dağılımından yalnızca birini seçin.")
    if not isinstance(kisit.get("gorevAdi"), str) or not kisit["gorevAdi"].strip():
        raise ValueError("Nöbet sayısı girmek için görev seçin.")
    return sayi["min"], sayi["max"]


def gorev_rol_adi(rol) -> str:
    """Fiziksel sütun numarasını görev adından ayırır."""
    return re.sub(r"\s+#\d+$", "", str(rol or "").strip())


def yetkili_roller(personel: SolverPersonel) -> Set[str]:
    return {
        ad for rol in (personel.yetkili_gorevler or ()) if (ad := gorev_rol_adi(rol))
    }


def kapali_roller(personeller, kisitlamalar=None) -> Set[str]:
    """Kişi bazında yalnız ana veya taşma grubuna ayrılan görevler."""
    roller = {
        gorev_rol_adi(p.kisitli_gorev)
        for p in personeller if p.kisitli_exclusive and p.kisitli_gorev
    }
    for k in (kisitlamalar or {}).values():
        if isinstance(k, dict) and k.get("exclusive") and k.get("gorevAdi"):
            roller.add(gorev_rol_adi(k["gorevAdi"]))
    return roller


def kisitli_goreve_uygun(rol, ana, tasma, istisnalar, ikinci_tasma=None):
    return not ana or rol in (ana, tasma, ikinci_tasma) or rol in istisnalar


def exclusive_goreve_uygun(rol, ana, tasma, kapali, exclusive, yetkiler, havuz_uyesi, ikinci_tasma=None):
    if rol in (ana, tasma, ikinci_tasma):
        return True
    if rol in kapali:
        return False
    return rol not in exclusive or rol in yetkiler or havuz_uyesi

@dataclass
class SolverGorev:
    id: int
    ad: str
    slot_idx: int
    base_name: str = ""
    exclusive: bool = False
    ayri_bina: bool = False
    bina_id: str = "ANA_BINA"
    kritik: bool = False
    istisna_politikasi: str = "kullanici_onayli"
    alternatif_gorevler: List[Dict[str, Any]] = field(default_factory=list)
    # Parser tarafından eksik görev listesi için eklenen yer tutucu slot.
    sentetik: bool = False
    # Fiziksel kapasite ve adalet kapsamÄ± ayrÄ± tutulur. Eski kayÄ±tlarda
    # alanlar bulunmadÄ±ÄŸÄ±nda her iki kapsam da aÃ§Ä±k kabul edilir.
    fiziksel_kapasiteye_dahil: bool = True
    adalet_hesabina_dahil: bool = True
    # AynÄ± aile iÃ§indeki fiziksel slotlarÄ±n ortak rol anahtarÄ±.
    gorev_ailesi: str = ""
    # EÄŸitim, koordinasyon veya kurum dÄ±ÅŸÄ± gibi slotlar iÃ§in kullanÄ±cÄ±ya
    # aÃ§Ä±k bir iÅŸaret. Tek baÅŸÄ±na kapasite davranÄ±ÅŸÄ±nÄ± deÄŸiÅŸtirmez.
    dis_gorev: bool = False

@dataclass
class SolverKural:
    tur: str
    kisiler: List[int] = field(default_factory=list)
    politika: str = "kullanici_onayli"
    asla_gevsetme: bool = False
    hedef_gun_sayisi: Optional[Union[int, str]] = None

    def __post_init__(self):
        # Yalnız tercihlerde sayı veya "hepsi" seçilebilir. Eski kayıtlarda
        # alan yoktur ve otomatik hedef kullanılır.
        ham = str(self.hedef_gun_sayisi).strip().lower()
        self.hedef_gun_sayisi = None
        if self.tur != 'birlikte' or self.politika != 'soft' or self.asla_gevsetme:
            return
        if ham == 'hepsi':
            self.hedef_gun_sayisi = ham
        elif re.fullmatch(r'[0-9]{1,2}', ham) and 1 <= int(ham) <= 31:
            self.hedef_gun_sayisi = int(ham)

    def birlikte_hedefi(self, uye_minimumu: int) -> int:
        """İstenen sayı kapasiteden ayrı raporlanır."""
        return self.hedef_gun_sayisi if isinstance(self.hedef_gun_sayisi, int) else uye_minimumu

    def birlikte_puani(self, model, ortak_gunler, indeks):
        """Ek ortak günleri engellemeden sayısal hedefe kadar puan ver."""
        if not isinstance(self.hedef_gun_sayisi, int):
            return ortak_gunler
        puan = model.NewIntVar(0, self.hedef_gun_sayisi, f'birlikte_puan_{indeks}')
        model.AddMinEquality(puan, [ortak_gunler, self.hedef_gun_sayisi])
        return puan


@dataclass
class SolverAtama:
    personel_id: int
    gun: int
    slot_idx: int
    gorev_adi: str = ""
    mazeret_onayli: bool = False

@dataclass
class HedefSonuc:
    basarili: bool
    hedefler: List[Dict]
    birlikte_atamalar: List[Dict]
    gorev_kotalari: Dict
    istatistikler: Dict
    mesaj: str

@dataclass
class SolverSonuc:
    basarili: bool
    atamalar: List[Dict]
    istatistikler: Dict
    sure_ms: int
    mesaj: str


@dataclass
class PlanPersonel:
    personel_id: int
    ad: str
    hedef_toplam: int = 0
    hedef_tipler: Dict[str, int] = field(default_factory=dict)
    gorev_kotalari: Dict[str, int] = field(default_factory=dict)
    kilitli: bool = False
    kaynak: str = "otomatik"
    kilitli_gunler: List[int] = field(default_factory=list)
    onerilen_gunler: List[int] = field(default_factory=list)
    onerilen_rol_gunleri: Dict[int, str] = field(default_factory=dict)
    gun_iskeleti_uygulanabilir: bool = False


@dataclass
class PlanKontrati:
    plan_hash: str
    kaynak: str
    olusturulan_ara_gun: int
    hedefler: Dict[int, Dict] = field(default_factory=dict)
    personeller: List[PlanPersonel] = field(default_factory=list)
    meta: Dict[str, Any] = field(default_factory=dict)
    uygulama: Dict[str, Any] = field(default_factory=dict)
    istatistikler: Dict[str, Any] = field(default_factory=dict)
    gun_iskeleti: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)
