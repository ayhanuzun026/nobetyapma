"""Cross-layer regression checks for scheduling, IDs, logging and retry strategy."""

import json
import sys
from copy import deepcopy
from unittest.mock import patch

from firestore_logger import _chunk_json, _redact
from gun_iskelet_planlayici import GunIskeletPlanlayici
from hedef_hesaplayici import HedefHesaplayici
from kapasite import (
    _what_if_senaryolari_coz,
    kapasite_hesapla,
    gun_bazli_fizibilite_kontrolu,
)
from ortools_solver import NobetSolver
from parsers import (
    parse_kapasite_personeller,
    parse_gorev_havuzlari,
    parse_gorev_kisitlamalari,
    parse_kurum_profili,
    parse_manuel_atamalar,
    parse_kurallar,
    parse_solver_gorevler,
    parse_solver_gorevler_nobet_coz,
    parse_solver_personeller_coz,
    parse_solver_personeller_hedef,
)
from planlayici import (
    frontend_kilitli_hedefleri_topla, plan_kontrati_hash_yenile, plan_girdi_hash,
    _hedef_hizli_on_kontrolu, plan_uygulama_override_from_data,
    ortak_plan_uret, plan_kontrati_snapshot_hazirla,
)
from main import _gorev_talep_raporu
from main import _gun_tipleri_kapsam_hatasi
from preflight_analyzer import analyze_preflight
from solve_strategy import solve_with_diagnostics
from solver_models import (
    HedefSonuc, SolverAtama, SolverGorev, SolverKural, SolverPersonel,
    SolverSonuc, PlanKontrati,
)
from utils import JS_MAX_SAFE_INTEGER, normalize_id


def _minimal_veri():
    gun_tipleri = {1: "hici", 2: "hici"}
    personeller = [SolverPersonel(id=1, ad="A")]
    gorevler = [SolverGorev(id=1, ad="Acil", slot_idx=0, base_name="Acil")]
    hedefler = {1: {"hedef_toplam": 1, "hedef_tipler": {"hici": 1}}}
    return gun_tipleri, personeller, gorevler, hedefler


def test_talep_raporu_ayar_ve_gercek_slot_farkini_aciklar():
    rapor = _gorev_talep_raporu(
        gun_sayisi=30,
        gun_tipleri={g: 'hici' for g in range(1, 31)},
        gorevler=[
            SolverGorev(id=1, ad='Mavi Kod #1', slot_idx=0, base_name='Mavi Kod'),
            SolverGorev(id=2, ad='Mavi Kod #2', slot_idx=1, base_name='Mavi Kod'),
        ],
        kapasite_ayarlari={'Mavi Kod': {'toplam': 50, 'hici': 50}},
    )
    assert rapor['toplam_talep'] == 60
    assert rapor['ayar_toplam'] == 50
    assert rapor['ayar_farki'] == -10
    assert rapor['gorevler'][0]['gercek_talep'] == 60
    assert rapor['uyari']


def test_kalite_skoru_kullanici_saat_degerlerini_kullanir():
    """Final kalite raporu hedef aşamasındaki kullanıcı saatleriyle eşleşir."""
    p1 = SolverPersonel(id=1, ad="A")
    p2 = SolverPersonel(id=2, ad="B")
    gorev = SolverGorev(id=1, ad="Acil", slot_idx=0, base_name="Acil")
    solver = NobetSolver(
        gun_sayisi=2,
        gun_tipleri={1: "hici", 2: "cmt"},
        personeller=[p1, p2],
        gorevler=[gorev],
        hedefler={1: {"hedef_toplam": 1}, 2: {"hedef_toplam": 1}},
        saat_degerleri={"hici": 12, "prs": 8, "cum": 8, "cmt": 4, "pzr": 8},
    )
    assert solver.saat["hici"] == 12
    kalite = solver._hesapla_kalite_skoru(
        {
            1: {"toplam": 1, "tipler": {"hici": 1}},
            2: {"toplam": 1, "tipler": {"cmt": 1}},
        },
        [],
        toplam_atama=2,
        toplam_slot=2,
    )
    assert kalite["saat_adaleti"] == 50.0, kalite


def test_birlikte_hedefi_gun_iskeleti_kesisimiyle_yapay_dusmez():
    """Soft gün iskeleti, fiziksel birlikte kapasiteyi hedef üst sınırı yapamaz."""
    p1 = SolverPersonel(id=1, ad="A")
    p2 = SolverPersonel(id=2, ad="B")
    gorevler = [
        SolverGorev(id=1, ad="Acil #1", slot_idx=0, base_name="Acil"),
        SolverGorev(id=2, ad="Acil #2", slot_idx=1, base_name="Acil"),
    ]
    solver = NobetSolver(
        gun_sayisi=2,
        gun_tipleri={1: "hici", 2: "hici"},
        personeller=[p1, p2],
        gorevler=gorevler,
        kurallar=[SolverKural(tur="birlikte", kisiler=[1, 2], politika="soft")],
        hedefler={1: {"hedef_toplam": 2}, 2: {"hedef_toplam": 2}},
        ara_gun=0,
        plan_kontrati={
            "uygulama": {"yetkili": True, "gun_iskeleti_kullan": True},
            "gun_iskeleti": {
                "aktif": True,
                "personel_gunleri": {"1": [1, 2], "2": [1]},
            },
        },
    )
    # Greedy iskelet kesişimi yalnızca 1 gün. Fiziksel ortak kapasite 2 gündür.
    assert solver._birlikte_tercih_hedefi([1, 2]) == 2


def test_ekim_modeli_8_gorev_30_gun_240_fiziksel_slotu_ve_220_ayar_farkini_aciklar():
    """Gerçek görev dağılımında fiziksel 240 slot sessizce 220'ye düşmemeli.

    Excel'deki görev ailelerini ayrı fiziksel slotlar olarak temsil ediyoruz.
    Kullanıcının görev kapasite ayarı 220 girilmişse bu yalnızca açıklanan bir
    ayar farkıdır. Fiziksel ve tam gün tipi hedefi yine 240 kalır.
    """
    gorevler = parse_solver_gorevler_nobet_coz({
        'gorevler': [
            {'id': 1, 'ad': 'Ameliyathane #1', 'baseName': 'Ameliyathane'},
            {'id': 2, 'ad': 'Ameliyathane #2', 'baseName': 'Ameliyathane'},
            {'id': 3, 'ad': 'Ameliyathane #3', 'baseName': 'Ameliyathane'},
            {'id': 4, 'ad': 'Mavi Kod #1', 'baseName': 'Mavi Kod'},
            {'id': 5, 'ad': 'Mavi Kod #2', 'baseName': 'Mavi Kod'},
            {'id': 6, 'ad': 'AMATEM', 'baseName': 'AMATEM', 'ayriBina': True,
             'binaId': 'AMATEM'},
            {'id': 7, 'ad': 'KVC', 'baseName': 'KVC', 'ayriBina': True,
             'binaId': 'KVC'},
            {'id': 8, 'ad': 'İki Eylül-Hiperbarik',
             'baseName': 'İki Eylül-Hiperbarik', 'ayriBina': True,
             'binaId': 'IKI_EYLUL'},
        ],
    }, 8)
    gun_tipleri = {gun: 'hici' for gun in range(1, 31)}
    rapor = _gorev_talep_raporu(
        gun_sayisi=30,
        gun_tipleri=gun_tipleri,
        gorevler=gorevler,
        kapasite_ayarlari={
            'Ameliyathane': {'toplam': 90, 'hici': 90},
            'Mavi Kod': {'toplam': 60, 'hici': 60},
            'AMATEM': {'toplam': 30, 'hici': 30},
            'KVC': {'toplam': 20, 'hici': 20},
            'İki Eylül-Hiperbarik': {'toplam': 20, 'hici': 20},
        },
    )

    assert rapor['gorev_sayisi_gunluk'] == 8
    assert rapor['toplam_talep'] == 240
    assert rapor['hedef_modeli_talebi'] == 240
    assert rapor['hedef_modeli_fark'] == 0
    assert rapor['ayar_toplam'] == 220
    assert rapor['ayar_farki'] == -20
    assert rapor['gun_tipleri_kapsami_tam'] is True
    assert rapor['sentetik_gorev_sayisi'] == 0
    assert {g.base_name for g in gorevler if g.base_name in {'KVC', 'İki Eylül-Hiperbarik'}} == {
        'KVC', 'İki Eylül-Hiperbarik'
    }
    assert {g.bina_id for g in gorevler if g.base_name in {'KVC', 'İki Eylül-Hiperbarik'}} == {
        'KVC', 'IKI_EYLUL'
    }


def test_talep_raporu_gun_tipleri_eksigini_aciklar():
    rapor = _gorev_talep_raporu(
        gun_sayisi=30,
        gun_tipleri={g: 'hici' for g in range(1, 29)},
        gorevler=[SolverGorev(id=1, ad='Acil', slot_idx=0, base_name='Acil')],
    )
    assert rapor['toplam_talep'] == 30
    assert rapor['hedef_modeli_talebi'] == 28
    assert rapor['hedef_modeli_fark'] == -2
    assert rapor['eksik_gunler'] == [29, 30]
    assert rapor['kritik_uyari']


def test_talep_raporu_sentetik_gorevleri_aciklar():
    gorevler = parse_solver_gorevler_nobet_coz(
        {'gorevler': [{'id': 1, 'ad': 'Ameliyathane'}]}, 3
    )
    rapor = _gorev_talep_raporu(
        gun_sayisi=30,
        gun_tipleri={g: 'hici' for g in range(1, 31)},
        gorevler=gorevler,
    )
    assert rapor['toplam_talep'] == 90
    assert rapor['kaynak_gorev_sayisi'] == 1
    assert rapor['sentetik_gorev_sayisi'] == 2
    assert rapor['gorev_tanim_uyarisi']


def test_talep_raporu_eksik_kapasite_ayarini_fiziksel_talepten_ayirir():
    rapor = _gorev_talep_raporu(
        gun_sayisi=30,
        gun_tipleri={g: 'hici' for g in range(1, 31)},
        gorevler=[
            SolverGorev(id=1, ad='Ameliyathane #1', slot_idx=0, base_name='Ameliyathane'),
            SolverGorev(id=2, ad='Mavi Kod #1', slot_idx=1, base_name='Mavi Kod'),
        ],
        kapasite_ayarlari={'Mavi Kod': {'toplam': 30, 'hici': 30}},
    )
    assert rapor['toplam_talep'] == 60
    assert rapor['ayar_toplam'] == 30
    assert rapor['ayar_tamamlanmis_toplam'] == 60
    assert rapor['ayar_eksik_roller'] == ['AMELIYATHANE']
    assert rapor['ayar_kapsami_tam'] is False
    assert rapor['ayar_farki'] == -30


def test_gun_tipi_kapsam_hatasi_plan_oncesi_aciklanir():
    yanit = _gun_tipleri_kapsam_hatasi(
        30, {g: 'hici' for g in range(1, 29)}
    )
    assert yanit is not None
    assert yanit.status_code == 400
    payload = yanit.get_json()
    assert payload['error_type'] == 'GunTipiKapsamHatasi'
    assert payload['gunTipiKapsam']['eksik_gunler'] == [29, 30]


def test_target_endpoint_rejects_incomplete_day_map_before_planning():
    import main
    from flask import Flask, request

    app = Flask(__name__)
    payload = {
        "yil": 2026,
        "ay": 2,
        "gunSayisi": 28,
        "slotSayisi": 1,
        "gunTipleri": {g: "hici" for g in range(1, 28)},
        "personeller": [{"id": 1, "ad": "A"}],
        "gorevler": [{"id": 1, "ad": "Acil", "baseName": "Acil"}],
    }
    with patch.object(main, '_authorized', return_value=True), patch.object(main, 'log_session'):
        with app.test_request_context('/', method='POST', json=payload):
            yanit = main.nobet_hedef_hesapla.__wrapped__(request)
    assert yanit.status_code == 400
    assert yanit.get_json()['error_type'] == 'GunTipiKapsamHatasi'


def test_target_endpoint_uses_calendar_days_when_day_count_is_omitted():
    import main
    from flask import Flask, request

    app = Flask(__name__)
    payload = {
        "yil": 2026,
        "ay": 2,
        "slotSayisi": 1,
        "araGun": 0,
        "personeller": [{"id": 1, "ad": "A"}],
        "gorevler": [{"id": 1, "ad": "Acil", "baseName": "Acil"}],
    }
    with patch.object(main, '_authorized', return_value=True), patch.object(main, 'log_session'):
        with app.test_request_context('/', method='POST', json=payload):
            yanit = main.nobet_hedef_hesapla.__wrapped__(request)
    assert yanit.status_code == 200, yanit.get_data(as_text=True)
    sonuc = yanit.get_json()
    assert sonuc['istatistikler']['toplam_slot'] == 28
    assert sonuc['talepRaporu']['toplam_talep'] == 28


def test_target_endpoint_rejects_calendar_day_count_mismatch():
    import main
    from flask import Flask, request

    app = Flask(__name__)
    payload = {
        "yil": 2026,
        "ay": 2,
        "gunSayisi": 30,
        "slotSayisi": 1,
        "gunTipleri": {g: "hici" for g in range(1, 31)},
        "personeller": [{"id": 1, "ad": "A"}],
        "gorevler": [{"id": 1, "ad": "Acil", "baseName": "Acil"}],
    }
    with patch.object(main, '_authorized', return_value=True), patch.object(main, 'log_session'):
        with app.test_request_context('/', method='POST', json=payload):
            yanit = main.nobet_hedef_hesapla.__wrapped__(request)
    assert yanit.status_code == 400
    assert yanit.get_json()['error_type'] == 'GunSayisiTakvimHatasi'


def test_ortak_plan_kontrati_talep_raporunu_tasir_fiziksel_talep_degismez():
    """Kapasite görünümü plan kontratına girer, fiziksel slot talebi korunur."""
    from planlayici import ortak_plan_uret

    gun_tipleri = {1: 'hici', 2: 'hici'}
    plan = ortak_plan_uret(
        gun_sayisi=2,
        gun_tipleri=gun_tipleri,
        personeller=[SolverPersonel(id=1, ad='A')],
        gorevler=[SolverGorev(id=1, ad='Acil', slot_idx=0, base_name='Acil')],
        ara_gun=0,
        gorev_kapasite_ayarlari={'Acil': {'toplam': 1, 'hici': 1}},
    )
    assert plan['basarili']
    rapor = plan['talep_raporu']
    assert rapor['toplam_talep'] == 2
    assert rapor['ayar_toplam'] == 1
    assert rapor['ayar_farki'] == -1
    assert plan['plan_kontrati'].meta['talep_raporu']['toplam_talep'] == 2
    assert plan['hedef_sonuc'].istatistikler['toplam_slot'] == 2


def test_birlikte_kuralinin_frontend_olmayan_varsayilani_soft():
    personeller = [
        SolverPersonel(id=1, ad='A'),
        SolverPersonel(id=2, ad='B'),
    ]
    kurallar = parse_kurallar({
        'kurallar': [{'tur': 'birlikte', 'kisiler': [1, 2]}]
    }, personeller)
    assert len(kurallar) == 1
    assert kurallar[0].politika == 'soft'


def test_feasibility_diagnostics_explain_zero_candidate_person():
    """Müsait kişi tüm rollerde yetki filtresine takılıyorsa nedeni görünür olmalı."""
    personel = SolverPersonel(id=1, ad="A", yetkili_gorevler={"BAŞKA"})
    gorev = SolverGorev(id=1, ad="ACİL", slot_idx=0, base_name="ACİL")
    solver = NobetSolver(
        gun_sayisi=2,
        gun_tipleri={1: "hici", 2: "hici"},
        personeller=[personel],
        gorevler=[gorev],
        hedefler={1: {"hedef_toplam": 2}},
        ara_gun=0,
        max_sure_saniye=1,
    )
    debug = solver._build_feasibility_diagnostics()
    profile = debug["aday_profilleri"][0]
    assert profile["aday_gun_sayisi"] == 0
    assert profile["musait_gun_sayisi"] == 2
    assert profile["neden_sayilari"]["yetki listesi"] == 1


def test_feasibility_common_budget_is_upper_bound_only():
    personel = SolverPersonel(id=1, ad="A")
    gorev = SolverGorev(id=1, ad="ACİL", slot_idx=0, base_name="ACİL")
    solver = NobetSolver(
        gun_sayisi=2,
        gun_tipleri={1: "hici", 2: "hici"},
        personeller=[personel],
        gorevler=[gorev],
        hedefler={1: {"hedef_toplam": 2}},
        ara_gun=0,
        max_sure_saniye=1,
    )
    budget = solver._build_feasibility_diagnostics()["ortak_butce_kapasitesi"]
    assert budget["kapasite_turu"] == "GEVSEK_UST_SINIR"
    assert budget["tam_doluluk_kaniti"] is False


def test_js_safe_ids():
    text_id = normalize_id("abc")
    large_int = normalize_id(10**30)
    assert 0 <= text_id <= JS_MAX_SAFE_INTEGER
    assert 0 <= large_int <= JS_MAX_SAFE_INTEGER
    assert normalize_id("1000000000000000000000000000000") == large_int
    assert normalize_id("abc") == text_id


def test_legacy_personel_ids_survive_preview_capacity_and_final_schedule():
    """Eski uzun numaralar ve metin kimlikleri aynı adlı kişileri ayırt eder."""
    import main
    from flask import Flask, request

    app = Flask(__name__)
    ids = [178000000000000030, "0012", "eski-3", 1780000000000.1234]
    data = {
        "yil": 2026, "ay": 2, "slotSayisi": 1, "araGun": 2, "maxSure": 5,
        "personeller": [{"id": pid, "ad": "Aynı"} for pid in ids],
        "gorevler": [{"ad": "Acil"}],
        "adilDagitim": True,
    }

    def call(endpoint):
        with app.test_request_context("/", method="POST", json=data):
            res = endpoint.__wrapped__(request)
            assert res.status_code == 200, res.get_data(as_text=True)
            body = res.get_json()
            assert body["basari"], body.get("mesaj")
            return body

    with patch.object(main, "_authorized", return_value=True), patch.object(main, "log_session"):
        plan = call(main.nobet_hedef_hesapla)
        expected = {str(ids[0]), "0012", "eski-3", ids[3]}
        assert {h["id"] for h in plan["hedefler"]} == expected
        assert set(plan["planKontrati"]["hedefler"]) == {str(normalize_id(pid)) for pid in ids}
        data.update(planHash=plan["planHash"], planKontrati=plan["planKontrati"])
        capacity = call(main.nobet_kapasite)
        assert {h["id"] for h in capacity["hedefler"]} == expected
        result = call(main.nobet_coz)
        assert {a["personel_id"] for a in result["atamalar"]} == expected
        assert {str(k["personel_id"]) for k in result["istatistikler"]["kisi_detay"]} == set(map(str, ids))

    raw = {"atamalar": [{"personel_id": normalize_id(ids[0])}]}
    partial = {"kismi_cozum": raw, "fizibilite": {"kismi_cozum": raw}}
    converted = main._istemci_kimliklerini_uygula(partial, data)
    for envelope in (converted, converted["fizibilite"]):
        assert envelope["kismi_cozum"]["atamalar"][0]["personel_id"] == str(ids[0])
    assert raw["atamalar"][0]["personel_id"] == normalize_id(ids[0])


def test_together_rule_without_policy_is_soft_but_explicit_hard_is_preserved():
    """Eski arayüz kayıtları birlikte kuralını günlük hard eşitliğe çevirmemeli."""
    personeller = [SolverPersonel(id=1, ad="A"), SolverPersonel(id=2, ad="B")]
    kurallar = parse_kurallar({
        "kurallar": [
            {"tur": "birlikte", "p1": 1, "p2": 2},
            {"tur": "birlikte", "p1": 1, "p2": 2, "politika": "hard"},
        ]
    }, personeller)
    assert [k.politika for k in kurallar] == ["soft", "hard"]
    assert kurallar[0].asla_gevsetme is False
    assert kurallar[1].asla_gevsetme is True


def test_preview_and_final_plan_input_hash_ignores_generated_targets():
    payload = {
        "yil": 2026, "ay": 9, "gunSayisi": 30, "slotSayisi": 1,
        "araGun": 2, "saatDegerleri": {"hici": 8},
        "personeller": [{"id": 1, "ad": "A", "gorevKotalari": {"R": 2}}],
        "gorevler": [{"id": "r", "ad": "R", "baseName": "R"}],
        "gorevKisitlamalari": [], "kurallar": [], "manuelAtamalar": [],
        "gorevHavuzlari": {}, "kilitliHedefler": {},
    }
    assert plan_girdi_hash(payload) == plan_girdi_hash(deepcopy(payload))
    degisen = deepcopy(payload)
    degisen["personeller"][0]["gorevKotalari"]["R"] = 3
    degisen["personeller"][0]["hici"] = 5
    assert plan_girdi_hash(payload) == plan_girdi_hash(degisen)
    degisen["manuelAtamalar"] = [{"personelId": 1, "gun": 1, "slotIdx": 0}]
    assert plan_girdi_hash(payload) != plan_girdi_hash(degisen)
    # Kesin adil dagitim modu plan girdisinin parcasidir. Mod degisince eski
    # hedef/plani sessizce yeniden kullanmak bayatlik kontrolunu deler.
    adil = deepcopy(payload)
    adil["adilDagitim"] = True
    assert plan_girdi_hash(payload) != plan_girdi_hash(adil)


def test_adil_dagitim_strict_override_is_explicit():
    strict = plan_uygulama_override_from_data({"adilDagitim": True})
    assert strict["toplam_hard"] is True
    assert strict["gun_tipi_toleransi"] == 0
    assert strict["gorev_kota_toleransi"] == 0
    assert plan_uygulama_override_from_data({"adilDagitim": False}) == {}
    assert plan_uygulama_override_from_data({
        "adilDagitim": True,
        "tamirPolitikasi": {"mod": "tamir", "otomatikGevsetme": True},
    }) == {}


def test_hedef_hizli_on_kontrol_cuma_mazeretini_solverdan_once_yakalar():
    """Tüm Cuma adayları mazeretliyse ağır hedef CP-SAT'i çalıştırma."""
    personeller = [
        SolverPersonel(id=1, ad="Ayşe", mazeret_gunleri={5}),
        SolverPersonel(id=2, ad="Veli", mazeret_gunleri={5}),
    ]
    gorevler = [SolverGorev(id=1, ad="Acil", slot_idx=0, base_name="Acil")]
    sonuc = _hedef_hizli_on_kontrolu(
        gun_sayisi=7,
        gun_tipleri={1: "hici", 2: "hici", 3: "hici", 4: "prs", 5: "cum", 6: "cmt", 7: "pzr"},
        personeller=personeller,
        gorevler=gorevler,
    )
    assert sonuc is not None
    assert sonuc.istatistikler["karar_durumu"] == "INFEASIBLE"
    assert sonuc.istatistikler["on_kontrol"]["kod"] == "GUN_BAZLI_MAZERET_KAPASITESI"
    assert sonuc.istatistikler["hedef_tanisi"]["neden"] == "gun_bazli_kapasite"


def test_hedef_hizli_on_kontrol_yeterli_arzda_modeli_engellemez():
    personeller = [
        SolverPersonel(id=1, ad="Ayşe", mazeret_gunleri=set()),
        SolverPersonel(id=2, ad="Veli", mazeret_gunleri=set()),
    ]
    gorevler = [SolverGorev(id=1, ad="Acil", slot_idx=0, base_name="Acil")]
    assert _hedef_hizli_on_kontrolu(
        gun_sayisi=2,
        gun_tipleri={1: "hici", 2: "hici"},
        personeller=personeller,
        gorevler=gorevler,
    ) is None


def test_ara_gun_semantigi():
    gun_tipleri = {g: "hici" for g in range(1, 6)}
    personel = SolverPersonel(id=1, ad="A")
    gorev = SolverGorev(id=1, ad="Acil", slot_idx=0, base_name="Acil")
    solver = NobetSolver(
        gun_sayisi=5,
        gun_tipleri=gun_tipleri,
        personeller=[personel],
        gorevler=[gorev],
        hedefler={1: {"hedef_toplam": 2, "hedef_tipler": {"hici": 2}}},
        ara_gun=2,
        max_sure_saniye=1,
    )
    assert solver._max_assignable_with_ara_gun([1, 2, 3, 4, 5]) == 2

    planlayici = object.__new__(GunIskeletPlanlayici)
    planlayici.ara_gun = 2
    planlayici.planlanan_gunler = {1: {1}}
    assert planlayici._ara_gun_ihlali_var_mi(1, 3) is True
    assert planlayici._ara_gun_ihlali_var_mi(1, 4) is False


def test_p0_http_preview_solve_and_stale_manual_edit():
    """Gerçek endpoint/parser/solver zinciri; yalnız auth ve log I/O sahtedir."""
    import main
    from flask import Flask, request
    from parsers import build_gun_tipleri

    app = Flask(__name__)
    data = {
        "sozlesmeSurumu": 2, "yil": 2026, "ay": 2,
        "gunSayisi": 28, "slotSayisi": 1, "araGun": 2, "maxSure": 5,
        "gunTipleri": build_gun_tipleri(2026, 2, 28, []),
        "personeller": [{"id": i, "ad": "Ayni Isim", "yillikGerceklesen": {"cmt": i},
                          "gecmisVeriDurumu": "tam"} for i in range(1, 5)],
        "gorevler": [{"id": 10, "ad": "Acil", "baseName": "Acil"}],
        "tamirPolitikasi": {"mod": "strict", "otomatikGevsetme": False},
        "saatDegerleri": {"hici": 7, "prs": 9, "cum": 15, "cmt": 23, "pzr": 17},
    }

    def call(endpoint, payload):
        with app.test_request_context('/', method='POST', json=payload):
            return endpoint.__wrapped__(request)

    with patch.object(main, '_authorized', return_value=True), patch.object(main, 'log_session'):
        preview = call(main.nobet_hedef_hesapla, data)
        assert preview.status_code == 200, preview.get_data(as_text=True)
        plan = preview.get_json()
        assert plan['basari'], plan
        final_data = deepcopy(data)
        final_data.pop('gunSayisi')
        final_data.pop('gunTipleri')
        final_data['planHash'] = plan['planHash']
        final_data['planKontrati'] = plan['planKontrati']
        for personel, hedef in zip(final_data['personeller'], plan['hedefler']):
            assert personel['id'] == hedef['id']
            personel['gorevKotalari'] = hedef.get('gorev_kotalari', {})
            for tip in ('hici', 'prs', 'cum', 'cmt', 'pzr'):
                personel[tip] = hedef.get('hedef_' + tip, 0)
        final = call(main.nobet_coz, final_data)
        assert final.status_code == 200, final.get_data(as_text=True)
        result = final.get_json()
        assert result['basari'], result
        assert len(result['atamalar']) == 28
        assert {a['personel_id'] for a in result['atamalar']} == {1, 2, 3, 4}

        modified = deepcopy(final_data)
        modified['manuelAtamalar'] = [{'personelId': 1, 'gun': 1, 'slotIdx': 0}]
        with patch.object(main, 'ortak_plan_uret') as planner:
            stale = call(main.nobet_coz, modified)
            assert stale.status_code == 409, stale.get_data(as_text=True)
            planner.assert_not_called()

        # Yeni manuel girdi yeniden hedef hesabına ve farklı imzaya yansır.
        modified.update(gunSayisi=28, gunTipleri=data['gunTipleri'])
        refreshed = call(main.nobet_hedef_hesapla, modified).get_json()
        assert refreshed['basari'], refreshed
        assert refreshed['planHash'] != plan['planHash']
        assert refreshed['planKontrati']['personeller'][0]['kilitli_gunler'] == [1]


def test_kapasite_hedef_asama_statusu_korunur():
    """Kapasite ön kontrolü hedefte durduğunda karar durumu maskelenmemeli."""
    import main
    from flask import Flask, request

    app = Flask(__name__)
    data = {
        "yil": 2026,
        "ay": 2,
        "slotSayisi": 1,
        "araGun": 2,
        "personeller": [{"id": 1, "ad": "A"}],
        "gorevler": [{"id": 10, "ad": "Acil", "baseName": "Acil"}],
    }

    def call(payload):
        with app.test_request_context('/', method='POST', json=payload):
            return main.nobet_kapasite.__wrapped__(request)

    for status in ("INFEASIBLE", "UNKNOWN"):
        hedef_sonuc = HedefSonuc(
            False, [], [], {},
            {"status": status, "karar_durumu": status},
            f"hedef {status}",
        )
        with patch.object(main, '_authorized', return_value=True), \
             patch.object(main, 'log_session'), \
             patch.object(main, 'ortak_plan_uret', return_value={
                 "basarili": False,
                 "mesaj": hedef_sonuc.mesaj,
                 "hedef_sonuc": hedef_sonuc,
                 "hedefler_map": {},
                 "plan_kontrati": None,
             }):
            response = call(data)

        assert response.status_code == 200
        result = response.get_json()
        assert result["durum"] == status
        assert result["karar_durumu"] == status
        assert result["asama"] == "HEDEF"
        assert result["kapsam"]["asama"] == "HEDEF"
        if status == "INFEASIBLE":
            assert result["uygulanabilir"] is False
        else:
            assert result["uygulanabilir"] is None


def test_kapasite_plan_hash_final_girdi_hashidir():
    """Kapasite ön izlemesinin hash'i final endpoint'inin bayatlık sözleşmesiyle aynı olmalı."""
    import main
    from flask import Flask, request

    app = Flask(__name__)
    data = {
        "yil": 2026,
        "ay": 2,
        "slotSayisi": 1,
        "araGun": 0,
        "personeller": [{"id": 1, "ad": "A"}],
        "gorevler": [{"id": 10, "ad": "Acil", "baseName": "Acil"}],
    }

    def call(payload):
        with app.test_request_context('/', method='POST', json=payload):
            return main.nobet_kapasite.__wrapped__(request)

    hedef = HedefSonuc(
        True,
        [{"id": 1, "ad": "A", "hedef_toplam": 1,
          "hedef_tipler": {"hici": 1, "prs": 0, "cum": 0, "cmt": 0, "pzr": 0}}],
        [], {}, {"status": "FEASIBLE"}, "ok",
    )
    from solver_models import PlanKontrati
    kontrat = PlanKontrati(
        plan_hash="contract-content-hash", kaynak="test", olusturulan_ara_gun=0,
        hedefler={1: {"hedef_toplam": 1,
                      "hedef_tipler": {"hici": 1, "prs": 0, "cum": 0, "cmt": 0, "pzr": 0},
                      "gorev_kotalari": {}, "ad": "A"}},
        personeller=[], meta={}, uygulama={}, istatistikler={}, gun_iskeleti={},
    )
    with patch.object(main, '_authorized', return_value=True), \
         patch.object(main, 'log_session'), \
         patch.object(main, 'ortak_plan_uret', return_value={
             "basarili": True,
             "mesaj": "ok",
             "hedef_sonuc": hedef,
             "hedefler_map": kontrat.hedefler,
             "plan_kontrati": kontrat,
         }), \
         patch.object(main, 'kapasite_hesapla', return_value={
             "durum": "FEASIBLE", "fizibilite": {"durum": "FEASIBLE"},
         }):
        response = call(data)

    assert response.status_code == 200
    result = response.get_json()
    assert result["planHash"] == main.plan_girdi_hash(data)
    assert result["planHash"] != kontrat.plan_hash


def test_kapasite_gecerli_plan_snapshotini_yeniden_hedeflemez():
    """Hazırlık kapasitesi, hedef ekranından gelen planı tekrar üretmemeli."""
    import main
    from flask import Flask, request

    app = Flask(__name__)
    data = {
        "yil": 2026,
        "ay": 2,
        "slotSayisi": 1,
        "araGun": 0,
        "personeller": [{"id": 1, "ad": "A"}, {"id": 2, "ad": "B"}],
        "gorevler": [{"id": 10, "ad": "Acil", "baseName": "Acil"}],
    }
    snapshot = {
        "plan_hash": "",
        "kaynak": "nobet_hedef_hesapla_ortak_plan",
        "olusturulan_ara_gun": 0,
        "hedefler": {
            1: {"hedef_toplam": 1, "hedef_tipler": {"hici": 1, "prs": 0, "cum": 0, "cmt": 0, "pzr": 0}, "gorev_kotalari": {}, "ad": "A"},
            2: {"hedef_toplam": 0, "hedef_tipler": {"hici": 0, "prs": 0, "cum": 0, "cmt": 0, "pzr": 0}, "gorev_kotalari": {}, "ad": "B"},
        },
        "personeller": [], "meta": {}, "uygulama": {}, "istatistikler": {},
        "gun_iskeleti": {},
    }
    snapshot["plan_hash"] = plan_kontrati_hash_yenile(snapshot)["plan_hash"]
    payload = {**data, "planHash": main.plan_girdi_hash(data), "planKontrati": snapshot}

    def call(body):
        with app.test_request_context('/', method='POST', json=body):
            return main.nobet_kapasite.__wrapped__(request)

    captured = {}
    def fake_kapasite(**kwargs):
        captured.update(kwargs)
        return {"durum": "FEASIBLE", "fizibilite": {"durum": "FEASIBLE"}}

    with patch.object(main, '_authorized', return_value=True), \
         patch.object(main, 'log_session'), \
         patch.object(main, 'ortak_plan_uret') as planner, \
         patch.object(main, 'kapasite_hesapla', side_effect=fake_kapasite):
        response = call(payload)

    assert response.status_code == 200, response.get_data(as_text=True)
    result = response.get_json()
    assert result["basari"] is True
    assert result["hedefler"][0]["id"] == 1
    assert result["hedefler"][0]["hedef_hici"] == 1
    planner.assert_not_called()
    assert captured["plan_kontrati"]["hedefler"][1]["hedef_toplam"] == 1


def test_nobet_coz_gecerli_plan_snapshotini_yeniden_hedeflemez():
    """Final endpoint'i kapasite/önizleme kontratını aynı hedeflerle tüketmeli."""
    import main
    from flask import Flask, request

    app = Flask(__name__)
    data = {
        "sozlesmeSurumu": 2,
        "yil": 2026,
        "ay": 2,
        "slotSayisi": 1,
        "araGun": 0,
        "personeller": [{"id": 1, "ad": "A"}, {"id": 2, "ad": "B"}],
        "gorevler": [{"id": 10, "ad": "Acil", "baseName": "Acil"}],
    }
    snapshot = {
        "plan_hash": "",
        "kaynak": "backend_ortak_plan",
        "olusturulan_ara_gun": 0,
        "hedefler": {
            1: {"hedef_toplam": 1, "hedef_tipler": {"hici": 1, "prs": 0, "cum": 0, "cmt": 0, "pzr": 0}, "gorev_kotalari": {}, "ad": "A"},
            2: {"hedef_toplam": 0, "hedef_tipler": {"hici": 0, "prs": 0, "cum": 0, "cmt": 0, "pzr": 0}, "gorev_kotalari": {}, "ad": "B"},
        },
        "personeller": [], "meta": {}, "uygulama": {}, "istatistikler": {},
        "gun_iskeleti": {},
    }
    snapshot["plan_hash"] = plan_kontrati_hash_yenile(snapshot)["plan_hash"]
    payload = {**data, "planHash": main.plan_girdi_hash(data), "planKontrati": snapshot}

    def call(body):
        with app.test_request_context('/', method='POST', json=body):
            return main.nobet_coz.__wrapped__(request)

    captured = {}

    def fake_solver(**kwargs):
        captured.update(kwargs)
        return SolverSonuc(
            True,
            [{"personel_id": 1, "personel_ad": "A", "gun": 1, "slot_idx": 0}],
            {"status": "FEASIBLE", "plan": {"kontrat": snapshot}, "kalite_skoru": {}},
            1,
            "ok",
        ), {}, {}, 0

    with patch.object(main, '_authorized', return_value=True), \
         patch.object(main, 'log_session'), \
         patch.object(main, 'ortak_plan_uret') as planner, \
         patch.object(main, 'solve_with_diagnostics', side_effect=fake_solver):
        response = call(payload)

    assert response.status_code == 200, response.get_data(as_text=True)
    result = response.get_json()
    assert result["basari"] is True
    planner.assert_not_called()
    assert captured["hedefler"][1]["hedef_toplam"] == 1
    assert captured["plan_kontrati"]["hedefler"][2]["hedef_toplam"] == 0


def test_nobet_coz_gecersiz_plan_snapshotini_reddeder():
    """Eksik kişi hedefi bulunan snapshot sessizce yeniden üretilmemeli."""
    import main
    from flask import Flask, request

    app = Flask(__name__)
    data = {
        "yil": 2026,
        "ay": 2,
        "slotSayisi": 1,
        "araGun": 0,
        "personeller": [{"id": 1, "ad": "A"}, {"id": 2, "ad": "B"}],
        "gorevler": [{"id": 10, "ad": "Acil", "baseName": "Acil"}],
    }
    invalid = {
        "plan_hash": "preview-contract",
        "kaynak": "test",
        "olusturulan_ara_gun": 0,
        "hedefler": {
            1: {"hedef_toplam": 0, "hedef_tipler": {"hici": 0}, "gorev_kotalari": {}, "ad": "A"},
        },
    }
    payload = {**data, "planHash": main.plan_girdi_hash(data), "planKontrati": invalid}
    with app.test_request_context('/', method='POST', json=payload):
        with patch.object(main, '_authorized', return_value=True), \
             patch.object(main, 'log_session'), \
             patch.object(main, 'ortak_plan_uret') as planner:
            response = main.nobet_coz.__wrapped__(request)
    assert response.status_code == 409, response.get_data(as_text=True)
    assert response.get_json()["error_type"] == "PlanSnapshotGecersiz"
    planner.assert_not_called()


def test_contract_v2_fields_and_explicit_target_locks():
    personel = parse_solver_personeller_hedef({
        "personeller": [{
            "id": "personel-a",
            "ad": "A",
            "isYukuKatsayisi": "0.5",
            "minNobet": "1",
            "maxNobet": "4",
            "esitlemedenMuaf": "false",
            "adaletGrubu": "sorumlu",
            "gecmisVeriDurumu": "tam",
            "yetkiliGorevler": ["AMATEM"],
        }]
    })[0]
    gorev = parse_solver_gorevler({
        "gorevler": [{
            "id": "amatem-1",
            "ad": "AMATEM",
            "baseName": "AMATEM",
            "ayriBina": True,
            "kritik": True,
            "gorevAilesi": "AMATEM_AILE",
            "fizikselKapasiteyeDahil": True,
            "adaletHesabinaDahil": False,
            "disGorev": False,
        }]
    })[0]

    assert personel.is_yuku_katsayisi == 0.5
    assert personel.min_nobet == 1
    assert personel.max_nobet == 4
    assert personel.esitlemeden_muaf is False
    assert personel.adalet_grubu == "sorumlu"
    assert personel.yetkili_gorevler == {"AMATEM"}
    assert gorev.bina_id == "AYRI_BINA:AMATEM"
    assert gorev.kritik is True and gorev.exclusive is True
    assert gorev.istisna_politikasi == "asla"
    assert gorev.gorev_ailesi == "AMATEM_AILE"
    assert gorev.fiziksel_kapasiteye_dahil is True
    assert gorev.adalet_hesabina_dahil is False

    coz_gorev = parse_solver_gorevler_nobet_coz({
        "gorevler": [{
            "id": "amatem-1",
            "ad": "AMATEM",
            "baseName": "AMATEM",
            "ayriBina": True,
            "binaId": "BINA-B",
            "gorevAilesi": "AMATEM_AILE",
            "fizikselKapasiteyeDahil": True,
            "adaletHesabinaDahil": False,
        }]
    }, 1)[0]
    assert coz_gorev.ayri_bina is True
    assert coz_gorev.bina_id == "BINA-B"
    assert coz_gorev.gorev_ailesi == "AMATEM_AILE"
    assert coz_gorev.adalet_hesabina_dahil is False

    from utils import gorev_aile_anahtari
    assert gorev_aile_anahtari(gorev) == "AMATEM_AILE"
    assert gorev_aile_anahtari(SolverGorev(
        id=3, ad="KVC", slot_idx=2, base_name="KVC", gorev_ailesi="KVC_AILE"
    )) == "KVC_AILE"

    personel.hedef_tipler = {"hici": 4}
    assert frontend_kilitli_hedefleri_topla([personel]) == {}
    kilitler = frontend_kilitli_hedefleri_topla(
        [personel], {str(personel.id): {"hici": 2}}
    )
    assert kilitler[personel.id]["hici"] == 2


def test_security_boolean_and_authoritative_pool_parsing():
    personeller = [SolverPersonel(id=1, ad="A")]
    gorevler = parse_solver_gorevler({
        "gorevler": [{
            "id": "amatem",
            "ad": "AMATEM",
            "baseName": "",
            "exclusive": "false",
            "kritik": "false",
        }]
    })
    assert gorevler[0].base_name == "AMATEM"
    assert gorevler[0].exclusive is False
    assert gorevler[0].kritik is False

    manuel = parse_manuel_atamalar({
        "manuelAtamalar": [{
            "personelId": 1,
            "gun": 1,
            "slotIdx": 0,
            "mazeretOnayli": "false",
        }]
    }, personeller, gorevler, 1)
    assert len(manuel) == 1
    assert manuel[0].mazeret_onayli is False

    havuzlar = parse_gorev_havuzlari({
        "gorevHavuzlari": {"AMATEM": []},
        "gorevKisitlamalari": [{
            "personelId": 1,
            "gorevAdi": "AMATEM",
            "tasmaGorevi": "AMATEM",
        }],
    }, gorevler, personeller)
    assert havuzlar == {"AMATEM": set()}

    # UI'daki havuz editörü yedek havuzdur; kısıtlı ana kişi backend'de
    # etkin havuzun parçası olarak korunmalıdır.
    yedek_havuz = parse_gorev_havuzlari({
        "gorevHavuzlariModu": "YEDEK",
        "gorevHavuzlari": {"AMATEM": []},
        "gorevKisitlamalari": [{"personelId": 1, "gorevAdi": "AMATEM"}],
    }, gorevler, personeller)
    assert yedek_havuz == {"AMATEM": {1}}

    # Sözleşme düzeltmesi yalnız parser çıktısında kalmamalı: ana kişi,
    # yedek listesinde yer almasa bile tam modelde görevin adayı olmalı.
    owner = SolverPersonel(id=1, ad="A", kisitli_gorev="AMATEM")
    solver = NobetSolver(
        gun_sayisi=1,
        gun_tipleri={1: "hici"},
        personeller=[owner],
        gorevler=gorevler,
        gorev_havuzlari=yedek_havuz,
        hedefler={1: {"hedef_toplam": 1}},
        ara_gun=0,
        max_sure_saniye=1,
    )
    assert solver._build_feasibility_diagnostics()["aday_profilleri"] == []

    try:
        parse_gorev_havuzlari(
            {"gorevHavuzlari": "gecersiz"}, gorevler, personeller
        )
    except ValueError:
        pass
    else:
        raise AssertionError("Malformed explicit task pool must fail closed")


def test_restricted_task_remains_restricted_with_authority_list():
    """Yetki listesi, kişi bazlı görev kısıtını genişletemez."""
    personeller = [
        SolverPersonel(id=1, ad="Sadece A", kisitli_gorev="A", yetkili_gorevler={"A", "B"}),
        SolverPersonel(id=2, ad="B2"),
    ]
    gorevler = [
        SolverGorev(id=1, ad="A", slot_idx=0, base_name="A"),
        SolverGorev(id=2, ad="B", slot_idx=1, base_name="B"),
    ]
    solver = NobetSolver(
        gun_sayisi=2,
        gun_tipleri={1: "hici", 2: "hici"},
        personeller=personeller,
        gorevler=gorevler,
        hedefler={1: {"hedef_toplam": 1}, 2: {"hedef_toplam": 1}},
        ara_gun=0,
        max_sure_saniye=2,
    )
    assert not solver._person_can_take_slot_on_day(1, 1, 1, set(), set())
    sonuc = solver.coz()
    assert sonuc.basarili, sonuc.mesaj
    assert [a["gorev_base"] for a in sonuc.atamalar if a["personel_id"] == 1] == ["A"]
    solver.manuel_atamalar = [SolverAtama(personel_id=1, gun=1, slot_idx=1)]
    assert "KISITLAMA_IHLALI" in {
        c["code"] for c in solver._manual_hard_conflict_diagnostics()
    }
    solver.kisitlama_istisna_map[(1, 1)] = {"B"}
    assert not solver._manual_hard_conflict_diagnostics()
    assert not solver._person_can_take_slot_on_day(1, 1, 2, set(), set())


def test_exclusive_person_group_and_critical_task_have_distinct_authority():
    data = {
        "personeller": [
            {"id": 1, "ad": "Ana", "mazeretler": [1]},
            {"id": 2, "ad": "Yedek", "yetkiliGorevler": ["A"]},
        ],
        "gorevler": [{"ad": "A #1", "baseName": "A", "kritik": True}],
        "gorevHavuzlariModu": "YEDEK",
        "gorevHavuzlari": {"A": [2]},
        "gorevKisitlamalari": [{"personelId": 1, "gorevAdi": "A", "exclusive": True}],
    }
    assert [p.id for p in parse_kapasite_personeller(data)] == [1, 2]
    gorevler = parse_solver_gorevler_nobet_coz(data, 1)
    personeller = parse_solver_personeller_coz(data, gorevler)
    personeller[0].mazeret_gunleri = {1}
    args = dict(gun_sayisi=1, gun_tipleri={1: "hici"}, personeller=personeller,
                gorevler=gorevler, ara_gun=0,
                gorev_havuzlari=parse_gorev_havuzlari(data, gorevler, personeller))
    assert args["gorev_havuzlari"] == {"A": {1, 2}}
    assert not HedefHesaplayici(
        **args, gorev_kisitlamalari=parse_gorev_kisitlamalari(data, personeller)
    ).hesapla().basarili
    solver = NobetSolver(**args, hedefler={1: {"hedef_toplam": 0}, 2: {"hedef_toplam": 1}},
                         manuel_atamalar=[SolverAtama(personel_id=2, gun=1, slot_idx=0)])
    assert "EXCLUSIVE_IHLALI" in {
        c["code"] for c in solver._manual_hard_conflict_diagnostics()
    }
    assert solver._build_feasibility_diagnostics()["slot_day_zero_candidate_count"] == 1
    # Sadece kritik görev ayarı kalırsa yetkili personel yeterlidir.
    personeller[0].kisitli_exclusive = False
    args["gorev_havuzlari"] = {}
    assert HedefHesaplayici(**args).hesapla().basarili
    sonuc = NobetSolver(**args, hedefler={1: {"hedef_toplam": 0}, 2: {"hedef_toplam": 1}}).coz()
    assert [a["personel_id"] for a in sonuc.atamalar] == [2]


def test_preflight_skeleton_and_solver_use_the_same_task_access():
    gorevler = [SolverGorev(id=1, ad="A #1", base_name="A", slot_idx=0, kritik=True)]
    for kapali, ana, tasma, yetki, havuz, istisna, uygun in [
        (False, None, None, {"A"}, {}, [], True),
        (False, None, None, {"B"}, {}, [], False),
        (False, None, None, {"A"}, {"A": set()}, [], False),
        (True, None, None, {"A"}, {"A": {2}}, [], False),
        (True, "B", "A", {"A", "B"}, {}, [], True),
        (False, "B", None, {"A", "B"}, {}, [], False),
        (False, "B", None, {"A", "B"}, {}, [{"personel_id": 2, "gun": 1, "istisna_gorev": "A"}], True),
    ]:
        personeller = [
            SolverPersonel(id=1, ad="Ana", kisitli_gorev="A", kisitli_exclusive=kapali,
                           mazeret_gunleri={1}),
            SolverPersonel(id=2, ad="Aday", kisitli_gorev=ana, tasma_gorevi=tasma,
                           yetkili_gorevler=yetki),
        ]
        args = dict(gun_sayisi=1, gun_tipleri={1: "hici"}, personeller=personeller,
                    gorevler=gorevler, kurallar=[], gorev_havuzlari=havuz,
                    kisitlama_istisnalari=istisna, manuel_atamalar=[], ara_gun=0)
        hazirlik = analyze_preflight(**args, plan_kontrati={})
        assert hazirlik["ozet"]["zero_candidate"] == int(not uygun), hazirlik
        iskelet = GunIskeletPlanlayici(**args, hedefler_map={})
        assert iskelet._role_personel_uygun_mu(2, "A", 1) == uygun
        solver = NobetSolver(**args, hedefler={2: {"hedef_toplam": 1}})
        assert solver._build_feasibility_diagnostics()["slot_day_zero_candidate_count"] == int(not uygun)


def test_restricted_role_preview_capacity_and_final_schedule():
    import main
    from flask import Flask, request

    app = Flask(__name__)
    data = {
        "yil": 2026, "ay": 2, "slotSayisi": 2, "araGun": 1, "maxSure": 5,
        "personeller": [{"id": i, "ad": f"P{i}", "yetkiliGorevler": ["A", "B"]}
                        for i in range(1, 5)],
        "gorevler": [{"ad": "A"}, {"ad": "B"}],
        "adilDagitim": True, "gorevHavuzlariModu": "YEDEK",
        "tamirPolitikasi": {"mod": "strict", "otomatikGevsetme": False},
    }

    def call(endpoint, payload):
        with app.test_request_context("/", method="POST", json=payload):
            response = endpoint.__wrapped__(request)
            assert response.status_code == 200, response.get_data(as_text=True)
            body = response.get_json()
            assert body["basari"], body.get("mesaj")
            return body

    with patch.object(main, "_authorized", return_value=True), patch.object(main, "log_session"):
        for exclusive, ids in ((False, [1]), (True, [1, 2])):
            data["gorevKisitlamalari"] = [
                {"personelId": i, "gorevAdi": "A", "exclusive": exclusive} for i in ids
            ]
            plan = call(main.nobet_hedef_hesapla, data)
            payload = dict(data, planHash=plan["planHash"], planKontrati=plan["planKontrati"])
            call(main.nobet_kapasite, payload)
            assignments = call(main.nobet_coz, payload)["atamalar"]
            assert len(assignments) == 56
            for pid in ids:
                roles = [a["gorev_base"] for a in assignments if a["personel_id"] == pid]
                assert roles == ["A"] * 14, roles
            if exclusive:
                assert {a["personel_id"] for a in assignments if a["gorev_base"] == "A"} == set(ids)


def test_tasma_kotalari_kisi_izinleri_ve_fiziksel_taleple_uyumlu():
    # A'da 4 yer ve 6 hedef var. Kişi başına yuvarlama üç kişiye de
    # birer B yazıyordu. İlk kişinin B yetkisi yok.
    personeller = [
        SolverPersonel(id=1, ad="P1", kisitli_gorev="A"),
        SolverPersonel(id=2, ad="P2", kisitli_gorev="A", tasma_gorevi="B"),
        SolverPersonel(id=3, ad="P3", kisitli_gorev="A", tasma_gorevi="B"),
        SolverPersonel(id=4, ad="P4", kisitli_gorev="B"),
    ]
    veri = dict(
        gun_sayisi=4, gun_tipleri={g: "hici" for g in range(1, 5)}, ara_gun=0,
        personeller=personeller,
        gorevler=[SolverGorev(id=1, ad="A", slot_idx=0), SolverGorev(id=2, ad="B", slot_idx=1)],
        manuel_atamalar=[SolverAtama(personel_id=2, gun=1, slot_idx=1)],
    )
    sonuc = HedefHesaplayici(
        **veri,
        kilitli_hedefler={p.id: {"hici": 2} for p in personeller},
        gorev_kisitlamalari={
            p.id: {"gorevAdi": p.kisitli_gorev, "tasmaGorevi": p.tasma_gorevi}
            for p in personeller
        },
    ).hesapla()
    assert sonuc.basarili, sonuc.mesaj
    hedefler = {h["id"]: h for h in sonuc.hedefler}
    kotalar = {pid: h["gorev_kotalari"] for pid, h in hedefler.items()}
    assert kotalar[1] == {"A": 2}, kotalar
    assert kotalar[2].get("B", 0) >= 1
    assert sum(kotalar[i].get("A", 0) for i in (1, 2, 3)) == 4
    assert sum(kotalar[i].get("B", 0) for i in (1, 2, 3)) == 2
    assert kotalar[4] == {}
    kapasite = kapasite_hesapla(
        **veri, slot_sayisi=2, hedefler=hedefler,
        plan_kontrati={"uygulama": {"yetkili": True, "toplam_hard": True,
                                    "gorev_kota_toleransi": 0, "gun_tipi_toleransi": 0}},
    )
    assert kapasite["durum"] == "FEASIBLE", kapasite


def test_tasma_kotalari_ayni_tipte_iki_farkli_gunu_ayirir():
    # Her gün iki kişi var ve her birine bir görev düşmeli. İkinci gün
    # yapılan manuel seçim diğer kişinin görevini de belirler.
    personeller = [
        SolverPersonel(id=i, ad=f"P{i}", kisitli_gorev="A", tasma_gorevi="B",
                       mazeret_gunleri={2 if i <= 2 else 1})
        for i in range(1, 5)
    ]
    sonuc = HedefHesaplayici(
        gun_sayisi=2, gun_tipleri={1: "hici", 2: "hici"}, ara_gun=0,
        personeller=personeller,
        gorevler=[SolverGorev(id=1, ad="A", slot_idx=0), SolverGorev(id=2, ad="B", slot_idx=1)],
        manuel_atamalar=[SolverAtama(personel_id=3, gun=2, slot_idx=1)],
        gorev_kisitlamalari={
            p.id: {"gorevAdi": "A", "tasmaGorevi": "B"} for p in personeller
        },
    ).hesapla()
    assert sonuc.basarili, sonuc.mesaj
    kotalar = {h["id"]: h["gorev_kotalari"] for h in sonuc.hedefler}
    assert kotalar[1]["A"] + kotalar[2]["A"] == 1
    assert kotalar[1].get("B", 0) + kotalar[2].get("B", 0) == 1
    assert kotalar[3] == {"A": 0, "B": 1}
    assert kotalar[4] == {"A": 1}


def test_task_restriction_preserves_day_type_distribution():
    """Görev kısıtındaki gün tipi kotası backend hedef modeline taşınır."""
    personeller = [SolverPersonel(id=1, ad="A")]
    parsed = parse_gorev_kisitlamalari({
        "gorevKisitlamalari": [{
            "personelId": 1,
            "gorevAdi": "AMATEM",
            "tasmaGorevi": "MAVI KOD",
            "exclusive": "true",
            "gunTipiDagilimi": {
                "hici": 2,
                "prs": -1,
                "cum": 1,
                "cmt": "bad",
                "pzr": 0,
            },
        }]
    }, personeller)
    assert parsed == {
        1: {
            "gorevAdi": "AMATEM",
            "tasmaGorevi": "MAVI KOD",
            "gunTipiDagilimi": {
                "hici": 2,
                "prs": 0,
                "cum": 1,
                "cmt": 0,
                "pzr": 0,
            },
            "exclusive": True,
        }
    }


def test_final_solver_enforces_restricted_task_day_type_distribution():
    """Final schedule must honor a restricted person's task/day-type cap."""
    data = {
        "personeller": [{"id": 1, "ad": "A", "hici": 1, "cum": 1}],
        "gorevler": [
            {"id": 1, "ad": "AMATEM", "baseName": "AMATEM"},
            {"id": 2, "ad": "B", "baseName": "B"},
        ],
        "gorevKisitlamalari": [{
            "personelId": 1,
            "gorevAdi": "AMATEM",
            "gunTipiDagilimi": {"hici": 0, "prs": 0, "cum": 1, "cmt": 0, "pzr": 0},
        }],
    }
    gorevler = parse_solver_gorevler_nobet_coz(data, 2)
    personeller = parse_solver_personeller_coz(data, gorevler)
    assert personeller[0].gorev_gun_tipi_dagilimlari == {
        "AMATEM": {"hici": 0, "prs": 0, "cum": 1, "cmt": 0, "pzr": 0}
    }
    solver = NobetSolver(
        gun_sayisi=2,
        gun_tipleri={1: "hici", 2: "cum"},
        personeller=personeller,
        gorevler=gorevler,
        hedefler={1: {
            "hedef_toplam": 2,
            "hedef_tipler": {"hici": 1, "prs": 0, "cum": 1, "cmt": 0, "pzr": 0},
            "gorev_kotalari": {"AMATEM": 1, "B": 1},
        }},
        ara_gun=0,
        max_sure_saniye=2,
    )
    sonuc = solver.coz()
    assert sonuc.basarili, sonuc.mesaj
    amatem = [a for a in sonuc.atamalar if a.get("gorev_base") == "AMATEM"]
    assert len(amatem) == 1
    assert amatem[0]["gun"] == 2



def test_backup_pool_principal_survives_solver_h10_filter():
    """YEDEK havuzunda kısıtlı ana kişi H10 ile yanlışlıkla elenmemeli."""
    base = {
        "gorevler": [{
            "id": 1,
            "ad": "R",
            "baseName": "R",
            "exclusive": False,
            "kritik": False,
        }],
        "personeller": [{"id": 1, "ad": "Ana"}],
        "gorevKisitlamalari": [{"personelId": 1, "gorevAdi": "R"}],
        "gorevHavuzlari": {"R": []},
    }
    gorevler = parse_solver_gorevler(base)
    personeller = parse_solver_personeller_coz(base, gorevler)

    strict_solver = NobetSolver(
        gun_sayisi=2,
        gun_tipleri={1: "hici", 2: "hici"},
        personeller=personeller,
        gorevler=gorevler,
        hedefler={1: {"hedef_toplam": 1}},
        ara_gun=0,
        gorev_havuzlari=parse_gorev_havuzlari(base, gorevler, personeller),
        max_sure_saniye=1,
    )
    strict_debug = strict_solver._build_feasibility_diagnostics()
    assert strict_debug["slot_day_zero_candidate_count"] == 2
    assert strict_debug["aday_profilleri"][0]["personel_id"] == 1

    yedek = dict(base, gorevHavuzlariModu="YEDEK")
    yedek_solver = NobetSolver(
        gun_sayisi=2,
        gun_tipleri={1: "hici", 2: "hici"},
        personeller=personeller,
        gorevler=gorevler,
        hedefler={1: {"hedef_toplam": 1}},
        ara_gun=0,
        gorev_havuzlari=parse_gorev_havuzlari(yedek, gorevler, personeller),
        max_sure_saniye=1,
    )
    yedek_debug = yedek_solver._build_feasibility_diagnostics()
    assert yedek_debug["slot_day_zero_candidate_count"] == 0
    assert yedek_debug["aday_profilleri"] == []


def _dort_kisilik_aylik_hedefler(gecmis, gun_tipleri, manuel=(), ay_sayilari=(8, 8, 8, 8)):
    personeller = [
        SolverPersonel(
            id=i, ad=f"P{i}", gecmis_veri_durumu=durum,
            yillik_gerceklesen=tipler,
            gecmis_donem={"aylar": list(range(1, ay_sayilari[i - 1] + 1))}
            if durum in {"tam", "kismi"} else {},
        )
        for i, (durum, tipler) in enumerate(gecmis, 1)
    ]
    sonuc = HedefHesaplayici(
        gun_sayisi=len(gun_tipleri),
        gun_tipleri=dict(enumerate(gun_tipleri, 1)),
        personeller=personeller,
        gorevler=[SolverGorev(id=1, ad="A", slot_idx=0, base_name="A")],
        ara_gun=2,
        manuel_atamalar=[SolverAtama(personel_id=1, gun=gun, slot_idx=0) for gun in manuel],
    ).hesapla()
    assert sonuc.basarili, sonuc.mesaj
    assert sum(h["hedef_toplam"] for h in sonuc.hedefler) == len(gun_tipleri)
    return {h["id"]: h for h in sonuc.hedefler}


def test_aylik_yuk_gecmisi_tek_ayda_kapatmaz():
    hedefler = _dort_kisilik_aylik_hedefler(
        [("tam", {"hici": n}) for n in (16, 12, 10, 5)], ["hici"] * 17,
    )
    toplamlar = [hedefler[i]["hedef_toplam"] for i in range(1, 5)]
    # Aynı müsaitlik ve katsayıda fazla nöbet, tarihsel açığı olan kişiye gider.
    assert toplamlar == [4, 4, 4, 5], toplamlar


def test_gecmis_aylik_ortalamanin_kesri_ek_nobeti_belirler():
    hedefler = _dort_kisilik_aylik_hedefler(
        [("tam", {"hici": n}) for n in (40, 39, 40, 40)], ["hici"] * 17,
    )
    # 39 / 8 ile 40 / 8 arasındaki açık tam sayıya yuvarlanırsa kaybolur.
    assert hedefler[2]["adalet"]["gecmis_aylik_ortalama"]["toplam"] == 4.875
    assert [hedefler[i]["hedef_toplam"] for i in range(1, 5)] == [4, 5, 4, 4]


def test_uc_ayda_bir_cumartesi_sifira_yuvarlanmaz():
    hedefler = _dort_kisilik_aylik_hedefler(
        [("tam", {"cmt": 1})] + [("tam", {"hici": 1})] * 3,
        ["hici"] * 15 + ["cmt"], ay_sayilari=(3, 3, 3, 3),
    )
    gecmis = hedefler[1]["adalet"]
    assert abs(gecmis["gecmis_aylik_ortalama"]["cmt"] - 1 / 3) < 1e-6
    assert gecmis["devir_once"]["cmt"] == 0.25
    assert hedefler[1]["hedef_cmt"] == 0
    assert sum(h["hedef_cmt"] for h in hedefler.values()) == 1
    assert all(h["hedef_toplam"] == 4 for h in hedefler.values())


def test_bos_ay_listesi_ile_kayitli_sifir_nobet_ayri_degerlendirilir():
    hedefler = _dort_kisilik_aylik_hedefler(
        [("kismi", {"hici": n}) for n in (0, 0, 4, 4)], ["hici"] * 17,
        ay_sayilari=(0, 1, 1, 1),
    )
    assert not hedefler[1]["adalet"]["gecmis_kullanildi"]
    assert hedefler[2]["adalet"]["gecmis_kullanildi"]
    assert [hedefler[i]["hedef_toplam"] for i in range(1, 5)] == [4, 5, 4, 4]


def test_eksik_gecmis_sifir_calismis_ay_sayilmaz():
    hedefler = _dort_kisilik_aylik_hedefler(
        [("tam", {"hici": 16})] * 3 + [("kismi", {"hici": 5})], ["hici"] * 17,
        ay_sayilari=(8, 8, 8, 1),
    )
    toplamlar = sorted(h["hedef_toplam"] for h in hedefler.values())
    assert toplamlar == [4, 4, 4, 5], toplamlar
    assert hedefler[4]["hedef_toplam"] == 4


def test_gecmis_ay_sayisi_farkliysa_aylik_ortalama_kullanilir():
    """Aynı aylık geçmiş yükü, kayıtlı ay sayısına göre karşılaştırılır."""
    hedefler = _dort_kisilik_aylik_hedefler(
        [
            ("tam", {"hici": 40}),  # 8 ay × 5 nöbet
            ("kismi", {"hici": 5}),   # 1 ay × 5 nöbet
            ("kismi", {"hici": 5}),
            ("kismi", {"hici": 5}),
        ],
        ["hici"] * 17, ay_sayilari=(8, 1, 1, 1),
    )
    for h in hedefler.values():
        assert h["adalet"]["gecmis_kullanildi"]
        assert h["adalet"]["gecmis_aylik_ortalama"]["toplam"] == 5
        assert h["adalet"]["devir_once"]["toplam"] == 0
    toplamlar = sorted(h["hedef_toplam"] for h in hedefler.values())
    assert toplamlar == [4, 4, 4, 5], toplamlar


def test_manuel_nobetler_aylik_yuke_dahildir():
    sabit = [1, 5, 9, 13]
    hedefler = _dort_kisilik_aylik_hedefler(
        [("bilinmiyor", {})] * 4, ["hici"] * 16, manuel=sabit,
    )
    assert [h["hedef_toplam"] for h in hedefler.values()] == [4] * 4
    assert hedefler[1]["adalet"]["hedef_gunler"] == sabit


def test_tek_rol_gun_tipi_tavani_kalan_nobetleri_dengeli_dagitir():
    # 17 / 4 = 4,25. Sadece bir kişinin tür bazında üç nöbet sınırı var.
    gun_tipleri = {g: "cmt" if g in (4, 8, 12, 16) else "hici" for g in range(1, 18)}
    sonuc = HedefHesaplayici(
        gun_sayisi=17, gun_tipleri=gun_tipleri, ara_gun=2,
        personeller=[SolverPersonel(id=i, ad=f"P{i}") for i in range(1, 5)],
        gorevler=[SolverGorev(id=1, ad="A", slot_idx=0, base_name="A")],
        gorev_kisitlamalari={
            1: {"gorevAdi": "A", "gunTipiDagilimi": {"hici": 2, "cmt": 1}},
        },
    ).hesapla()
    assert sonuc.basarili, sonuc.mesaj
    hedefler = {h["id"]: h for h in sonuc.hedefler}
    assert hedefler[1]["hedef_hici"] == 2 and hedefler[1]["hedef_cmt"] == 1
    assert sorted(hedefler[i]["hedef_toplam"] for i in (2, 3, 4)) == [4, 5, 5]
    assert sorted(g for h in hedefler.values() for g in h["adalet"]["hedef_gunler"]) == list(gun_tipleri)


def test_kullanici_kotasi_ve_manuel_hucre_hedef_ve_son_planda_korunur():
    veri = dict(
        gun_sayisi=6, gun_tipleri={g: "hici" for g in range(1, 7)}, ara_gun=2,
        personeller=[SolverPersonel(id=i, ad=f"P{i}") for i in range(1, 7)],
        gorevler=[SolverGorev(id=i + 1, ad=rol, base_name=rol, slot_idx=i)
                  for i, rol in enumerate(("A", "B"))],
        manuel_atamalar=[SolverAtama(personel_id=1, gun=1, slot_idx=1, gorev_adi="B")],
    )
    plan = ortak_plan_uret(**veri, gorev_kota_overrides={1: {"A": 1, "B": 1}})
    assert plan["basarili"], plan["mesaj"]
    # Her gün iki kişi ve arada iki boş gün olduğundan P1'in ikinci günü 4.
    beklenen = {"1": "B", "4": "A"}
    hedef = next(h for h in plan["hedef_sonuc"].hedefler if h["id"] == 1)
    assert hedef["adalet"]["hedef_rol_gunleri"] == beklenen
    snapshot = json.loads(json.dumps(plan["plan_kontrati"].to_dict()))
    hazir = plan_kontrati_snapshot_hazirla(snapshot, veri["personeller"], ara_gun=2)
    assert hazir is not None
    assert hazir["gun_iskeleti"]["hedef_ipuclari"]["1"] == beklenen
    assert hazir["hedefler"][1]["gorev_kotalari"] == {"A": 1, "B": 1}
    sonuc = NobetSolver(
        **veri, hedefler=hazir["hedefler"], plan_kontrati=hazir, max_sure_saniye=3,
    ).coz()
    assert sonuc.basarili and len(sonuc.atamalar) == 12, sonuc.mesaj
    assert {(a["gun"], a["slot_idx"]) for a in sonuc.atamalar if a["personel_id"] == 1} == {(1, 1), (4, 0)}
    snapshot["gun_iskeleti"]["hedef_ipuclari"]["1"]["4"] = "B"
    assert plan_kontrati_snapshot_hazirla(snapshot, veri["personeller"], ara_gun=2) is None

    # B'yi sıfırlamak ilk günkü manuel hücreyle çelişir. İkisi de korunmalı.
    celiski = ortak_plan_uret(**veri, gorev_kota_overrides={1: {"B": 0}})
    assert not celiski["basarili"]
    assert celiski["hedef_sonuc"].istatistikler["karar_durumu"] == "INFEASIBLE"


def test_esdeger_uc_farkli_rolde_uclu_ayni_gun_calistirilir():
    roller = ("Ameliyathane", "KVC", "Mavi Kod")
    sonuc = HedefHesaplayici(
        gun_sayisi=6, gun_tipleri={g: "hici" for g in range(1, 7)}, ara_gun=2,
        personeller=[
            SolverPersonel(id=i + 1, ad=f"P{i + 1}", yetkili_gorevler={roller[i % 3]})
            for i in range(9)
        ],
        gorevler=[SolverGorev(id=i + 1, ad=rol, base_name=rol, slot_idx=i)
                  for i, rol in enumerate(roller)],
        birlikte_kurallar=[SolverKural(tur="birlikte", kisiler=[1, 2, 3], politika="soft")],
    ).hesapla()
    assert sonuc.basarili, sonuc.mesaj
    hedefler = {h["id"]: h["adalet"]["hedef_rol_gunleri"] for h in sonuc.hedefler}
    ortak = set(hedefler[1]) & set(hedefler[2]) & set(hedefler[3])
    assert len(ortak) == 2, hedefler
    assert all(tuple(hedefler[i][g] for i in (1, 2, 3)) == roller for g in ortak)
    assert sonuc.istatistikler["adalet"]["birlikte_tam_gun"] == 2


def test_tek_slotta_birlikte_tercihi_dolulugu_engellemez_zorunlu_kural_korunur():
    def hesapla(politika):
        return HedefHesaplayici(
            gun_sayisi=6, gun_tipleri={g: "hici" for g in range(1, 7)}, ara_gun=2,
            personeller=[SolverPersonel(id=i, ad=f"P{i}") for i in range(1, 4)],
            gorevler=[SolverGorev(id=1, ad="A", slot_idx=0, base_name="A")],
            birlikte_kurallar=[SolverKural(tur="birlikte", kisiler=[1, 2], politika=politika)],
        ).hesapla()

    esnek = hesapla("soft")
    assert esnek.basarili, esnek.mesaj
    assert [h["hedef_toplam"] for h in esnek.hedefler] == [2, 2, 2]
    assert esnek.istatistikler["adalet"]["birlikte_tam_gun"] == 0
    assert esnek.istatistikler["birlikte_gruplar"][0]["hedef_minimumu"] == 2
    zorunlu = hesapla("hard")
    assert not zorunlu.basarili
    assert zorunlu.istatistikler["karar_durumu"] == "INFEASIBLE"


def test_gecmis_saat_farki_tum_cumartesileri_tek_kisiye_yigmaz():
    hedefler = _dort_kisilik_aylik_hedefler(
        [("tam", {"hici": 12})] + [("tam", {"hici": 8, "cmt": 4})] * 3,
        ["hici", "hici", "hici", "cmt"] * 4,
    )
    # Herkesin bir cumartesi ve üç hafta içi alması mümkün.
    assert [h["hedef_toplam"] for h in hedefler.values()] == [4] * 4
    assert [h["saat"] for h in hedefler.values()] == [48] * 4
    assert [h["hedef_cmt"] for h in hedefler.values()] == [1] * 4


def test_historical_saturday_debt_changes_target():
    gun_tipleri = {1: "cmt", 2: "cmt"}
    personeller = [
        SolverPersonel(
            id=1,
            ad="Fazla",
            yillik_gerceklesen={"cmt": 8},
            gecmis_veri_durumu="tam",
        ),
        SolverPersonel(
            id=2,
            ad="Eksik",
            yillik_gerceklesen={"cmt": 3},
            gecmis_veri_durumu="tam",
        ),
    ]
    sonuc = HedefHesaplayici(
        gun_sayisi=2,
        gun_tipleri=gun_tipleri,
        personeller=personeller,
        gorevler=[SolverGorev(id=1, ad="A", slot_idx=0, base_name="A")],
        ara_gun=0,
    ).hesapla()
    assert sonuc.basarili is True, sonuc.mesaj
    hedefler = {h["id"]: h for h in sonuc.hedefler}
    assert hedefler[2]["hedef_cmt"] > hedefler[1]["hedef_cmt"], hedefler
    assert sonuc.istatistikler["adalet"]["tarihsel_karsilastirma_personel_sayisi"] == 2


def test_workload_coefficient_and_min_max_targets():
    gun_tipleri = {gun: "hici" for gun in range(1, 7)}
    personeller = [
        SolverPersonel(id=1, ad="Sorumlu", is_yuku_katsayisi=0.5),
        SolverPersonel(id=2, ad="Normal", is_yuku_katsayisi=1.0),
    ]
    sonuc = HedefHesaplayici(
        gun_sayisi=6,
        gun_tipleri=gun_tipleri,
        personeller=personeller,
        gorevler=[SolverGorev(id=1, ad="A", slot_idx=0, base_name="A")],
        ara_gun=0,
    ).hesapla()
    assert sonuc.basarili is True, sonuc.mesaj
    hedefler = {h["id"]: h["hedef_toplam"] for h in sonuc.hedefler}
    assert hedefler == {1: 2, 2: 4}, hedefler

    sinirli = [
        SolverPersonel(id=1, ad="Min", min_nobet=3, max_nobet=3),
        SolverPersonel(id=2, ad="Kalan"),
    ]
    sinir_sonucu = HedefHesaplayici(
        gun_sayisi=4,
        gun_tipleri={gun: "hici" for gun in range(1, 5)},
        personeller=sinirli,
        gorevler=[SolverGorev(id=1, ad="A", slot_idx=0, base_name="A")],
        ara_gun=0,
    ).hesapla()
    assert sinir_sonucu.basarili is True, sinir_sonucu.mesaj
    sinir_hedefleri = {h["id"]: h["hedef_toplam"] for h in sinir_sonucu.hedefler}
    assert sinir_hedefleri[1] == 3, sinir_hedefleri


def test_fairness_redistributes_unavailable_and_exempt_capacity():
    gun_tipleri = {gun: "hici" for gun in range(1, 7)}
    gorevler = [SolverGorev(id=1, ad="A", slot_idx=0, base_name="A")]
    kapasite_sonucu = HedefHesaplayici(
        gun_sayisi=6,
        gun_tipleri=gun_tipleri,
        personeller=[
            SolverPersonel(id=1, ad="Yok", mazeret_gunleri=set(gun_tipleri)),
            SolverPersonel(id=2, ad="Normal", is_yuku_katsayisi=1.0),
            SolverPersonel(id=3, ad="Cift", is_yuku_katsayisi=2.0),
        ],
        gorevler=gorevler,
        ara_gun=0,
    ).hesapla()
    assert kapasite_sonucu.basarili is True, kapasite_sonucu.mesaj
    kapasite_hedefleri = {
        h["id"]: h["hedef_toplam"] for h in kapasite_sonucu.hedefler
    }
    assert kapasite_hedefleri == {1: 0, 2: 2, 3: 4}, kapasite_hedefleri

    muaf_sonucu = HedefHesaplayici(
        gun_sayisi=6,
        gun_tipleri=gun_tipleri,
        personeller=[
            SolverPersonel(id=1, ad="Muaf", esitlemeden_muaf=True, min_nobet=2),
            SolverPersonel(id=2, ad="Normal", is_yuku_katsayisi=1.0),
            SolverPersonel(id=3, ad="Cift", is_yuku_katsayisi=2.0),
        ],
        gorevler=gorevler,
        ara_gun=0,
    ).hesapla()
    assert muaf_sonucu.basarili is True, muaf_sonucu.mesaj
    muaf_hedefleri = {h["id"]: h["hedef_toplam"] for h in muaf_sonucu.hedefler}
    assert muaf_hedefleri == {1: 2, 2: 1, 3: 3}, muaf_hedefleri


def test_havuz_arzi_confined_kisilerin_toplam_hedefini_sinirlar():
    # Kişi-gün-görev birleşik kapasite: yalnız TEK role çalışabilen (confined)
    # kişilerin toplam hedefi, o rolün fiziksel slot arzını (slot × gün) aşamaz.
    # C,D'ye büyük geçmiş borç verilir → adalet onları azaltıp tüm yükü
    # AMATEM'e hapsedilmiş A,B,E'ye yığmak ister; havuz arzı buna sınır koyar.
    gun_tipleri = {gun: "hici" for gun in range(1, 7)}  # 6 gün
    gorevler = [
        SolverGorev(id=1, ad="AMATEM", slot_idx=0, base_name="AMATEM", exclusive=True),
        SolverGorev(id=2, ad="MAVI", slot_idx=1, base_name="MAVI"),
    ]
    personeller = [
        SolverPersonel(id=1, ad="A", gecmis_veri_durumu="tam", yillik_gerceklesen={"hici": 0}),
        SolverPersonel(id=2, ad="B", gecmis_veri_durumu="tam", yillik_gerceklesen={"hici": 0}),
        SolverPersonel(id=3, ad="E", gecmis_veri_durumu="tam", yillik_gerceklesen={"hici": 0}),
        SolverPersonel(id=4, ad="C", gecmis_veri_durumu="tam", yillik_gerceklesen={"hici": 50}),
        SolverPersonel(id=5, ad="D", gecmis_veri_durumu="tam", yillik_gerceklesen={"hici": 50}),
    ]
    sonuc = HedefHesaplayici(
        gun_sayisi=6,
        gun_tipleri=gun_tipleri,
        personeller=personeller,
        gorevler=gorevler,
        gorev_havuzlari={"AMATEM": {1, 2, 3}, "MAVI": {4, 5}},
        ara_gun=0,
    ).hesapla()
    assert sonuc.basarili is True, sonuc.mesaj
    hedefler = {h["id"]: h["hedef_toplam"] for h in sonuc.hedefler}
    # AMATEM arzı = 1 slot × 6 gün = 6 → hapsedilmiş {1,2,3} toplamı ≤ 6
    assert hedefler[1] + hedefler[2] + hedefler[3] <= 6, hedefler
    # MAVI arzı = 6 → hapsedilmiş {4,5} toplamı ≤ 6
    assert hedefler[4] + hedefler[5] <= 6, hedefler
    # Toplam slot korunur (2 slot × 6 gün = 12)
    assert sum(hedefler.values()) == 12, hedefler


def test_havuz_arzi_gun_tipi_bazinda_sinirlar():
    # Gün tipi granülerliği: toplam kapasite bol olsa bile, confined kişilerin
    # tek bir gün tipindeki hedefi o rolün o tipteki slot arzını aşamaz.
    # 4 gün hici + 2 gün cmt. AMATEM cmt arzı = 1 slot × 2 gün = 2.
    # C,D'ye büyük cmt borcu → adalet tüm cmt yükünü AMATEM'e hapsedilmiş
    # A,B'ye yığmak ister (toplam kapasite buna izin verir) → gün tipi sınırı keser.
    gun_tipleri = {1: "hici", 2: "hici", 3: "hici", 4: "hici", 5: "cmt", 6: "cmt"}
    gorevler = [
        SolverGorev(id=1, ad="AMATEM", slot_idx=0, base_name="AMATEM", exclusive=True),
        SolverGorev(id=2, ad="MAVI", slot_idx=1, base_name="MAVI"),
    ]
    personeller = [
        SolverPersonel(id=1, ad="A", gecmis_veri_durumu="tam", yillik_gerceklesen={"cmt": 0}),
        SolverPersonel(id=2, ad="B", gecmis_veri_durumu="tam", yillik_gerceklesen={"cmt": 0}),
        SolverPersonel(id=3, ad="C", gecmis_veri_durumu="tam", yillik_gerceklesen={"cmt": 50}),
        SolverPersonel(id=4, ad="D", gecmis_veri_durumu="tam", yillik_gerceklesen={"cmt": 50}),
    ]
    sonuc = HedefHesaplayici(
        gun_sayisi=6,
        gun_tipleri=gun_tipleri,
        personeller=personeller,
        gorevler=gorevler,
        gorev_havuzlari={"AMATEM": {1, 2}, "MAVI": {3, 4}},
        ara_gun=0,
    ).hesapla()
    assert sonuc.basarili is True, sonuc.mesaj
    tipler = {h["id"]: h["hedef_tipler"] for h in sonuc.hedefler}
    # AMATEM cmt arzı = 2 → hapsedilmiş {1,2}'nin cmt toplamı ≤ 2
    assert tipler[1]["cmt"] + tipler[2]["cmt"] <= 2, tipler
    # AMATEM hici arzı = 1 × 4 = 4 → {1,2} hici toplamı ≤ 4
    assert tipler[1]["hici"] + tipler[2]["hici"] <= 4, tipler
    # Tüm cmt slotları (2 rol × 2 gün = 4) dağıtılmalı → toplam korunur
    toplam = {h["id"]: h["hedef_toplam"] for h in sonuc.hedefler}
    assert sum(toplam.values()) == 12, toplam


def test_rol_transport_hall_alt_kume_ihlalini_yakalar():
    # Kişi-gün-görev BİRLEŞİK model (transport fizibilitesi): confined-tekil üst
    # sınırın KAÇIRDIĞI Hall-tipi çapraz uygunluğu yakalar. A,B rolleri herkese
    # açık; C rolünü yalnız P1,P2,P3 yapabilir ama her biri tek bir güne müsait
    # → C talebi (1 slot × 4 gün = 4) yalnız 3 kişi-gün ile karşılanabilir ve
    # gün4'te hiç C-yapabilen müsait değil → count seviyesinde infeasible.
    # Kimse TEK role hapsedilmediği için eski confined sınır bunu göremez;
    # transport fizibilitesi hedef modelini INFEASIBLE yapar (çizelge modelinin
    # dolduramayacağı hedef üretmek yerine boş slotu kökten engeller).
    gun_tipleri = {1: "hici", 2: "hici", 3: "hici", 4: "hici"}
    gorevler = [
        SolverGorev(id=1, ad="A", slot_idx=0, base_name="A"),
        SolverGorev(id=2, ad="B", slot_idx=1, base_name="B"),
        SolverGorev(id=3, ad="C", slot_idx=2, base_name="C"),
    ]
    personeller = [
        SolverPersonel(id=1, ad="P1", mazeret_gunleri={2, 3, 4}),  # C yapabilir, yalnız gün1
        SolverPersonel(id=2, ad="P2", mazeret_gunleri={1, 3, 4}),  # C yapabilir, yalnız gün2
        SolverPersonel(id=3, ad="P3", mazeret_gunleri={1, 2, 4}),  # C yapabilir, yalnız gün3
        SolverPersonel(id=4, ad="P4"),
        SolverPersonel(id=5, ad="P5"),
        SolverPersonel(id=6, ad="P6"),
        SolverPersonel(id=7, ad="P7"),
    ]
    sonuc = HedefHesaplayici(
        gun_sayisi=4,
        gun_tipleri=gun_tipleri,
        personeller=personeller,
        gorevler=gorevler,
        gorev_havuzlari={
            "A": {1, 2, 3, 4, 5, 6, 7},
            "B": {1, 2, 3, 4, 5, 6, 7},
            "C": {1, 2, 3},
        },
        ara_gun=0,
    ).hesapla()
    assert sonuc.basarili is False, (
        "Rol-transport karşılanamayan C talebini yakalamalı; üretilen hedefler: "
        f"{[(h['id'], h['hedef_toplam']) for h in sonuc.hedefler]}"
    )


def test_rol_transport_gecerli_kismi_rol_dagilimini_elemez():
    # Transport güvenli üst sınırdır: gerçekten fizibil kısmi-rol dağılımını
    # ASLA elemez. C'yi 3 kişi yapabilir ve 4 günün her birinde en az biri
    # müsait → C talebi (4) karşılanabilir; model feasible kalmalı.
    gun_tipleri = {1: "hici", 2: "hici", 3: "hici", 4: "hici"}
    gorevler = [
        SolverGorev(id=1, ad="A", slot_idx=0, base_name="A"),
        SolverGorev(id=2, ad="B", slot_idx=1, base_name="B"),
        SolverGorev(id=3, ad="C", slot_idx=2, base_name="C"),
    ]
    personeller = [
        SolverPersonel(id=1, ad="P1"),  # C yapabilir, tüm günler müsait
        SolverPersonel(id=2, ad="P2"),  # C yapabilir, tüm günler müsait
        SolverPersonel(id=3, ad="P3"),  # C yapabilir, tüm günler müsait
        SolverPersonel(id=4, ad="P4"),
        SolverPersonel(id=5, ad="P5"),
        SolverPersonel(id=6, ad="P6"),
        SolverPersonel(id=7, ad="P7"),
    ]
    sonuc = HedefHesaplayici(
        gun_sayisi=4,
        gun_tipleri=gun_tipleri,
        personeller=personeller,
        gorevler=gorevler,
        gorev_havuzlari={
            "A": {1, 2, 3, 4, 5, 6, 7},
            "B": {1, 2, 3, 4, 5, 6, 7},
            "C": {1, 2, 3},
        },
        ara_gun=0,
    ).hesapla()
    assert sonuc.basarili is True, sonuc.mesaj
    hedefler = {h["id"]: h["hedef_toplam"] for h in sonuc.hedefler}
    # C talebi 4; yalnız {1,2,3} yapabilir → toplam hedefleri ≥ 4 olmalı.
    assert hedefler[1] + hedefler[2] + hedefler[3] >= 4, hedefler
    assert sum(hedefler.values()) == 12, hedefler


def test_unknown_history_is_not_treated_as_zero_debt():
    sonuc = HedefHesaplayici(
        gun_sayisi=4,
        gun_tipleri={gun: "hici" for gun in range(1, 5)},
        personeller=[
            SolverPersonel(id=1, ad="Bilinmiyor", gecmis_veri_durumu="bilinmiyor"),
            SolverPersonel(
                id=2,
                ad="Tek Tam",
                gecmis_veri_durumu="tam",
                yillik_gerceklesen={"hici": 8},
            ),
        ],
        gorevler=[SolverGorev(id=1, ad="A", slot_idx=0, base_name="A")],
        ara_gun=0,
    ).hesapla()
    assert sonuc.basarili is True, sonuc.mesaj
    hedefler = {h["id"]: h["hedef_toplam"] for h in sonuc.hedefler}
    assert hedefler == {1: 2, 2: 2}, hedefler


def test_target_day_model_enforces_spacing_and_together_intersection():
    kilitli_sonuc = HedefHesaplayici(
        gun_sayisi=4,
        gun_tipleri={1: "cmt", 2: "hici", 3: "hici", 4: "cmt"},
        personeller=[
            SolverPersonel(id=1, ad="A", mazeret_gunleri={3}),
            SolverPersonel(id=2, ad="B"),
        ],
        gorevler=[SolverGorev(id=1, ad="A", slot_idx=0, base_name="A")],
        ara_gun=2,
        kilitli_hedefler={
            1: {"hici": 1, "prs": 0, "cum": 0, "cmt": 1, "pzr": 0}
        },
    ).hesapla()
    assert kilitli_sonuc.basarili is False

    ortak_sonuc = HedefHesaplayici(
        gun_sayisi=3,
        gun_tipleri={1: "cum", 2: "cum", 3: "cum"},
        personeller=[
            SolverPersonel(id=1, ad="A", mazeret_gunleri={3}),
            SolverPersonel(id=2, ad="B", mazeret_gunleri={1}),
            SolverPersonel(id=3, ad="C"),
            SolverPersonel(id=4, ad="D"),
            SolverPersonel(id=5, ad="E"),
        ],
        gorevler=[
            SolverGorev(id=1, ad="A1", slot_idx=0, base_name="A"),
            SolverGorev(id=2, ad="A2", slot_idx=1, base_name="A"),
            SolverGorev(id=3, ad="A3", slot_idx=2, base_name="A"),
        ],
        birlikte_kurallar=[
            SolverKural(tur="birlikte", kisiler=[1, 2], politika="hard")
        ],
        ara_gun=0,
    ).hesapla()
    assert ortak_sonuc.basarili is True, ortak_sonuc.mesaj
    ortak_hedefler = {h["id"]: h["hedef_toplam"] for h in ortak_sonuc.hedefler}
    assert ortak_hedefler[1] == ortak_hedefler[2]
    assert ortak_hedefler[1] <= 1, ortak_hedefler


def test_target_fairness_keeps_weekday_and_weekend_mix_when_available():
    """Two-or-more targets use both WD and WE when both are available."""
    sonuc = HedefHesaplayici(
        gun_sayisi=4,
        gun_tipleri={1: "hici", 2: "hici", 3: "cum", 4: "cum"},
        personeller=[SolverPersonel(id=1, ad="A"), SolverPersonel(id=2, ad="B")],
        gorevler=[SolverGorev(id=1, ad="Acil", slot_idx=0, base_name="Acil")],
        ara_gun=0,
    ).hesapla()
    assert sonuc.basarili is True, sonuc.mesaj
    hedefler = {h["id"]: h for h in sonuc.hedefler}
    for hedef in hedefler.values():
        assert hedef["hedef_toplam"] >= 2, hedefler
        assert hedef["hedef_we"] >= 1, hedefler
        assert hedef["hedef_wd"] >= 1, hedefler


def test_target_transport_honors_person_role_restrictions_without_pool():
    """Target transport must reject role demand the final model cannot place.

    Two staff can work only role A, while the only unrestricted staff member
    is unavailable on the third day. Role B therefore has three required
    slots but only two feasible person-days. The old target model skipped
    transport when no explicit pool was present and could still emit six
    person-day targets.
    """
    sonuc = HedefHesaplayici(
        gun_sayisi=3,
        gun_tipleri={1: "hici", 2: "hici", 3: "hici"},
        personeller=[
            SolverPersonel(id=1, ad="A1", kisitli_gorev="A"),
            SolverPersonel(id=2, ad="A2", yetkili_gorevler={"A"}),
            SolverPersonel(id=3, ad="B", mazeret_gunleri={3}),
        ],
        gorevler=[
            SolverGorev(id=1, ad="A", slot_idx=0, base_name="A"),
            SolverGorev(id=2, ad="B", slot_idx=1, base_name="B"),
        ],
        ara_gun=0,
    ).hesapla()

    assert sonuc.basarili is False
    assert "Plan" in sonuc.mesaj or "hedef" in sonuc.mesaj.lower()


def test_together_capacity_uses_real_date_intersection():
    hesaplayici = HedefHesaplayici(
        gun_sayisi=3,
        gun_tipleri={1: "cum", 2: "cum", 3: "cum"},
        personeller=[
            SolverPersonel(id=1, ad="A", mazeret_gunleri={3}),
            SolverPersonel(id=2, ad="B", mazeret_gunleri={1}),
        ],
        gorevler=[
            SolverGorev(id=1, ad="A #1", slot_idx=0, base_name="A"),
            SolverGorev(id=2, ad="A #2", slot_idx=1, base_name="A"),
        ],
        ara_gun=0,
    )
    assert hesaplayici.personeller[1].musait_tipler["cum"] == 2
    assert hesaplayici.personeller[2].musait_tipler["cum"] == 2
    assert hesaplayici._birlikte_ortak_musait_tipler([1, 2])["cum"] == 1

    tek_slot = HedefHesaplayici(
        gun_sayisi=3,
        gun_tipleri={1: "cum", 2: "cum", 3: "cum"},
        personeller=[SolverPersonel(id=1, ad="A"), SolverPersonel(id=2, ad="B")],
        gorevler=[SolverGorev(id=1, ad="A", slot_idx=0, base_name="A")],
        ara_gun=0,
    )
    assert tek_slot._birlikte_ortak_musait_tipler([1, 2])["cum"] == 0


def _takas_solver(personeller, gorevler=None, ara_gun=2, gun_sayisi=3, kurum_profili="genel"):
    if gorevler is None:
        gorevler = [SolverGorev(id=1, ad="R", slot_idx=0, base_name="R")]
    hedefler = {
        p.id: {"hedef_toplam": 1, "hedef_tipler": {"hici": 1}} for p in personeller
    }
    return NobetSolver(
        gun_sayisi=gun_sayisi,
        gun_tipleri={g: "hici" for g in range(1, gun_sayisi + 1)},
        personeller=personeller,
        gorevler=gorevler,
        hedefler=hedefler,
        ara_gun=ara_gun,
        max_sure_saniye=2,
        kurum_profili=kurum_profili,
    )


def _aragun_istisnali_danisman_solver():
    return NobetSolver(
        gun_sayisi=2,
        gun_tipleri={1: "hici", 2: "hici"},
        personeller=[SolverPersonel(id=1, ad="A")],
        gorevler=[SolverGorev(id=1, ad="R", slot_idx=0, base_name="R")],
        hedefler={1: {"hedef_toplam": 2, "hedef_tipler": {"hici": 2}}},
        ara_gun=1,
        aragun_istisnalari=[{"personel_id": 1, "gun1": 1, "gun2": 2}],
        max_sure_saniye=2,
    )


def test_rol_kapasite_danismani_aragun_istisnasini_hesaba_katar():
    solver = _aragun_istisnali_danisman_solver()
    debug = solver._build_feasibility_diagnostics()

    assert debug["role_ara_gun_capacity_issues"] == [], debug
    assert solver._max_assignable_with_ara_gun([1, 2], personel_id=1) == 2


def test_bos_slot_aciklamasi_aragun_istisnasini_engel_saymaz():
    solver = _aragun_istisnali_danisman_solver()
    aciklamalar = solver._bos_slot_aciklamalari([
        {"gun": 1, "slot_idx": 0, "personel_id": 1},
    ])
    gun2 = next(item for item in aciklamalar if item["gun"] == 2)

    assert gun2["sebep_sayilari"].get("ara_gun", 0) == 0, gun2
    assert gun2["sebep_sayilari"].get("serbest") == 1, gun2


def test_bos_slot_neden_ozeti_sayfaya_sigmayan_tum_slotlari_sayar():
    """240->220 gibi sonuçlarda neden özeti ilk 40 slotla sınırlı kalmamalı."""
    solver = NobetSolver(
        gun_sayisi=3,
        gun_tipleri={1: "hici", 2: "hici", 3: "hici"},
        personeller=[SolverPersonel(id=1, ad="A")],
        gorevler=[SolverGorev(id=1, ad="R", slot_idx=0, base_name="R")],
        hedefler={1: {"hedef_toplam": 1}},
        ara_gun=0,
        max_sure_saniye=1,
    )
    ozet = {}
    aciklamalar = solver._bos_slot_aciklamalari(
        [{"gun": 1, "slot_idx": 0, "personel_id": 1}],
        ozet=ozet,
    )

    assert len(aciklamalar) == 2
    assert ozet["bos_slot_sayisi"] == 2
    assert sum(ozet["neden_sayilari"].values()) == 2
    assert ozet["rol_bazli"]["R"]["bos_slot"] == 2


def test_takas_danismani_aragun_istisnali_cifti_uygun_kabul_eder():
    solver = _aragun_istisnali_danisman_solver()
    oneriler = solver._bos_slot_takas_onerileri([
        {"gun": 1, "slot_idx": 0, "personel_id": 1},
    ])
    dogrudan = [
        oneri for oneri in oneriler
        if oneri["tur"] == "dogrudan_atama" and oneri["gun"] == 2
    ]

    assert len(dogrudan) == 1, oneriler
    assert dogrudan[0]["personel_id"] == 1


def test_takas_onerileri_ikili_takas_dogrudan_ve_negatif():
    # "Atanamama durumunda sor" — boş slotlar için salt-okunur, doğrulanmış
    # eyleme dönük öneriler (çoklu çözüm kartı). Analiz solve'dan bağımsız
    # (elle kurulmuş çözüm üzerinden) test edilir; her öneri sert kısıtlara
    # (mazeret/ara_gün/kota/ayrı) karşı geçerlidir.

    # 1) İKİLİ TAKAS: (2,0) boş; P yalnız ara_gün nedeniyle giremiyor (gün1'de
    #    nöbeti var), Q gün2'de mazeretli ama gün1'i doldurabilir → P'yi gün2'ye
    #    taşı, P'nin gün1 yerini Q doldursun.
    solver = _takas_solver([
        SolverPersonel(id=1, ad="P"),
        SolverPersonel(id=2, ad="Q", mazeret_gunleri={2}),
        SolverPersonel(id=3, ad="F"),
    ])
    atamalar = [
        {"gun": 1, "slot_idx": 0, "personel_id": 1},
        {"gun": 3, "slot_idx": 0, "personel_id": 3},
    ]
    oneriler = solver._bos_slot_takas_onerileri(atamalar)
    ikili = [o for o in oneriler if o["gun"] == 2 and o["tur"] == "ikili_takas"]
    assert len(ikili) == 1, oneriler
    o = ikili[0]
    assert o["tasinan_personel_id"] == 1
    assert o["tasinan_kaynak_gun"] == 1
    assert o["yerine_personel_id"] == 2

    # 2) DOĞRUDAN ATAMA: (2,0) boş; Q boşta, uygun ve müsait → doğrudan atanır.
    solver2 = _takas_solver([
        SolverPersonel(id=1, ad="P"),
        SolverPersonel(id=2, ad="Q"),
        SolverPersonel(id=3, ad="F"),
    ])
    oneriler2 = solver2._bos_slot_takas_onerileri(atamalar)
    dogrudan = [o for o in oneriler2 if o["gun"] == 2 and o["tur"] == "dogrudan_atama"]
    assert len(dogrudan) == 1, oneriler2
    assert dogrudan[0]["personel_id"] == 2

    # 3) NEGATİF: tek kişi, kotası dolu, takas için ikinci kişi yok → öneri yok.
    solver3 = _takas_solver([SolverPersonel(id=1, ad="P")])
    oneriler3 = solver3._bos_slot_takas_onerileri(
        [{"gun": 1, "slot_idx": 0, "personel_id": 1}]
    )
    assert oneriler3 == [], oneriler3


def test_leksikografik_bos_slot_onceligi_ve_gozlemlenebilir():
    # Leksikografik (çok geçişli) çözüm: Tier 1 boş slotu kesin öncelikle
    # minimize eder, Tier 2 bunu sabitleyip ağırlıklı amacı çözer. Tamamen
    # doldurulabilir bir senaryoda boş slot 0 olmalı ve leksikografik yolun
    # kullanıldığı istatistikte gözlemlenebilir olmalı (yeni sözleşme).
    gun_tipleri = {1: "hici", 2: "hici", 3: "hici", 4: "hici"}
    personeller = [
        SolverPersonel(id=1, ad="A"),
        SolverPersonel(id=2, ad="B"),
        SolverPersonel(id=3, ad="C"),
        SolverPersonel(id=4, ad="D"),
    ]
    gorevler = [
        SolverGorev(id=1, ad="S1", slot_idx=0, base_name="S1"),
        SolverGorev(id=2, ad="S2", slot_idx=1, base_name="S2"),
    ]
    hedefler = {
        p.id: {"hedef_toplam": 2, "hedef_tipler": {"hici": 2}} for p in personeller
    }
    ortak = dict(
        gun_sayisi=4,
        gun_tipleri=gun_tipleri,
        gorevler=gorevler,
        hedefler=hedefler,
        ara_gun=0,
        max_sure_saniye=3,
    )

    leks = NobetSolver(personeller=deepcopy(personeller), **ortak).coz()
    assert leks.basarili is True, leks.mesaj
    assert leks.istatistikler["leksikografik_kullanildi"] is True
    assert leks.istatistikler["bos_slot_sayisi"] == 0, leks.istatistikler

    # Kontrol: leksikografik kapalıyken tek geçiş kullanılır (bayrak False) ve
    # yine geçerli çözüm üretir. Leksikografik boş slotu asla artırmaz.
    tek = NobetSolver(
        personeller=deepcopy(personeller), leksikografik=False, **ortak
    ).coz()
    assert tek.basarili is True, tek.mesaj
    assert tek.istatistikler["leksikografik_kullanildi"] is False
    assert leks.istatistikler["bos_slot_sayisi"] <= tek.istatistikler["bos_slot_sayisi"]


def test_separate_rule_is_building_based():
    gun_tipleri = {1: "hici"}
    personeller = [SolverPersonel(id=1, ad="A"), SolverPersonel(id=2, ad="B")]
    hedefler = {
        1: {"hedef_toplam": 1, "hedef_tipler": {"hici": 1}},
        2: {"hedef_toplam": 1, "hedef_tipler": {"hici": 1}},
    }
    kural = SolverKural(tur="ayri", kisiler=[1, 2], politika="hard", asla_gevsetme=True)

    ayni_bina = NobetSolver(
        gun_sayisi=1,
        gun_tipleri=gun_tipleri,
        personeller=deepcopy(personeller),
        gorevler=[
            SolverGorev(id=1, ad="A1", slot_idx=0, base_name="A1", bina_id="ANA"),
            SolverGorev(id=2, ad="A2", slot_idx=1, base_name="A2", bina_id="ANA"),
        ],
        kurallar=[kural],
        hedefler=hedefler,
        ara_gun=0,
        max_sure_saniye=2,
    ).coz()
    assert len(ayni_bina.atamalar) <= 1, ayni_bina.atamalar

    farkli_bina = NobetSolver(
        gun_sayisi=1,
        gun_tipleri=gun_tipleri,
        personeller=deepcopy(personeller),
        gorevler=[
            SolverGorev(id=1, ad="A1", slot_idx=0, base_name="A1", bina_id="ANA"),
            SolverGorev(id=2, ad="B1", slot_idx=1, base_name="B1", bina_id="EK"),
        ],
        kurallar=[kural],
        hedefler=hedefler,
        ara_gun=0,
        max_sure_saniye=2,
    ).coz()
    assert len(farkli_bina.atamalar) == 2, farkli_bina.atamalar


def test_together_is_hard_and_manual_ara_gun_is_not_implicit():
    gun_tipleri = {1: "hici", 2: "hici"}
    gorevler = [
        SolverGorev(id=1, ad="A #1", slot_idx=0, base_name="A"),
        SolverGorev(id=2, ad="A #2", slot_idx=1, base_name="A"),
    ]
    personeller = [
        SolverPersonel(id=1, ad="A", mazeret_gunleri={2}),
        SolverPersonel(id=2, ad="B", mazeret_gunleri={1}),
    ]
    hedefler = {
        1: {"hedef_toplam": 1, "hedef_tipler": {"hici": 1}},
        2: {"hedef_toplam": 1, "hedef_tipler": {"hici": 1}},
    }
    plan = {
        "plan_hash": "birlikte-hard",
        "kaynak": "test",
        "olusturulan_ara_gun": 0,
        "hedefler": hedefler,
        "gun_iskeleti": {"aktif": False},
        "uygulama": {
            "yetkili": True,
            "toplam_hard": True,
            "gun_tipi_toleransi": 0,
            "gorev_kota_toleransi": 0,
            "gun_iskeleti_kullan": False,
        },
        "meta": {},
    }
    birlikte_sonucu = NobetSolver(
        gun_sayisi=2,
        gun_tipleri=gun_tipleri,
        personeller=personeller,
        gorevler=gorevler,
        kurallar=[SolverKural(tur="birlikte", kisiler=[1, 2])],
        hedefler=hedefler,
        plan_kontrati=plan,
        ara_gun=0,
        max_sure_saniye=2,
    ).coz()
    assert birlikte_sonucu.basarili is False
    assert birlikte_sonucu.istatistikler["status"] == "INFEASIBLE"

    manuel_solver = NobetSolver(
        gun_sayisi=2,
        gun_tipleri=gun_tipleri,
        personeller=[SolverPersonel(id=1, ad="A")],
        gorevler=[SolverGorev(id=1, ad="A", slot_idx=0, base_name="A")],
        manuel_atamalar=[
            SolverAtama(personel_id=1, gun=1, slot_idx=0),
            SolverAtama(personel_id=1, gun=2, slot_idx=0),
        ],
        hedefler={1: {"hedef_toplam": 2, "hedef_tipler": {"hici": 2}}},
        ara_gun=1,
        max_sure_saniye=2,
    )
    conflict_codes = {c["code"] for c in manuel_solver._manual_hard_conflict_diagnostics()}
    assert "ARA_GUN_IHLALI" in conflict_codes
    assert manuel_solver.aragun_istisna_set == set()


def test_together_soft_target_requires_a_slot_for_every_group_member():
    """Üçlü grubun iki fiziksel aile slotu varsa birlikte hedefi sıfırdır."""
    personeller = [
        SolverPersonel(id=1, ad="A"),
        SolverPersonel(id=2, ad="B"),
        SolverPersonel(id=3, ad="C"),
    ]
    gorevler = [
        SolverGorev(id=1, ad="Ameliyathane #1", slot_idx=0, base_name="Ameliyathane"),
        SolverGorev(id=2, ad="Mavi Kod #1", slot_idx=1, base_name="Mavi Kod"),
    ]
    hedefler = {
        pid: {"hedef_toplam": 1, "hedef_tipler": {"hici": 1}}
        for pid in (1, 2, 3)
    }
    solver = NobetSolver(
        gun_sayisi=1,
        gun_tipleri={1: "hici"},
        personeller=personeller,
        gorevler=gorevler,
        kurallar=[SolverKural(tur="birlikte", kisiler=[1, 2, 3], politika="soft")],
        hedefler=hedefler,
        ara_gun=0,
        max_sure_saniye=2,
    )
    assert solver._birlikte_tercih_hedefi([1, 2, 3]) == 0

    # Rapor da iki üyeyi üçlü grubun tamamı gibi göstermemeli.
    rapor = solver._hesapla_birlikte_grup_istatistikleri([
        {"gun": 1, "slot_idx": 0, "personel_id": 1, "gorev_base": "Ameliyathane"},
        {"gun": 1, "slot_idx": 1, "personel_id": 2, "gorev_base": "Mavi Kod"},
    ])
    assert rapor[0]["uyumlu_gun_sayisi"] == 0


def test_together_target_is_zero_when_one_member_has_no_target():
    """Birlikte hedef, sıfır hedefli üyeyi pozitif hedefe zorlamaz."""
    personeller = [
        SolverPersonel(id=1, ad="A"),
        SolverPersonel(id=2, ad="B"),
    ]
    solver = NobetSolver(
        gun_sayisi=2,
        gun_tipleri={1: "hici", 2: "hici"},
        personeller=personeller,
        gorevler=[
            SolverGorev(id=1, ad="A #1", slot_idx=0, base_name="A"),
            SolverGorev(id=2, ad="A #2", slot_idx=1, base_name="A"),
        ],
        kurallar=[SolverKural(tur="birlikte", kisiler=[1, 2], politika="soft")],
        hedefler={
            1: {"hedef_toplam": 2, "hedef_tipler": {"hici": 2}},
            2: {"hedef_toplam": 0, "hedef_tipler": {"hici": 0}},
        },
        ara_gun=0,
        max_sure_saniye=1,
    )
    assert solver._birlikte_tercih_hedefi([1, 2]) == 0


def test_manuel_aragun_tanisi_istisnali_zincirde_tum_ciftleri_kontrol_eder():
    """Komşu çift istisnaları, kapsamdaki ilk-son ihlalini gizleyemez."""
    solver = NobetSolver(
        gun_sayisi=3,
        gun_tipleri={1: "hici", 2: "hici", 3: "hici"},
        personeller=[SolverPersonel(id=1, ad="A")],
        gorevler=[SolverGorev(id=1, ad="R", slot_idx=0, base_name="R")],
        manuel_atamalar=[
            SolverAtama(personel_id=1, gun=1, slot_idx=0),
            SolverAtama(personel_id=1, gun=2, slot_idx=0),
            SolverAtama(personel_id=1, gun=3, slot_idx=0),
        ],
        aragun_istisnalari=[
            {"personel_id": 1, "gun1": 1, "gun2": 2},
            {"personel_id": 1, "gun1": 2, "gun2": 3},
        ],
        hedefler={1: {"hedef_toplam": 3, "hedef_tipler": {"hici": 3}}},
        ara_gun=2,
        max_sure_saniye=2,
    )

    conflicts = solver._manual_hard_conflict_diagnostics()
    ara_gun_pairs = {
        (item["gun1"], item["gun2"])
        for item in conflicts
        if item["code"] == "ARA_GUN_IHLALI"
    }
    assert ara_gun_pairs == {(1, 3)}, conflicts

    sonuc = solver.minimum_bosluk_coz(2)
    assert sonuc.basarili is False
    assert sonuc.istatistikler["status"] == "MANUAL_CONFLICT"


def test_critical_role_quota_is_not_authority():
    gorev = SolverGorev(
        id=1,
        ad="AMATEM",
        slot_idx=0,
        base_name="AMATEM",
        exclusive=True,
        kritik=True,
        bina_id="AMATEM_BINASI",
        istisna_politikasi="asla",
    )
    personeller = [SolverPersonel(id=1, ad="Yetkili"), SolverPersonel(id=2, ad="Yetkisiz")]
    solver = NobetSolver(
        gun_sayisi=1,
        gun_tipleri={1: "hici"},
        personeller=personeller,
        gorevler=[gorev],
        gorev_havuzlari={"AMATEM": {1}},
        manuel_atamalar=[SolverAtama(personel_id=2, gun=1, slot_idx=0)],
        hedefler={
            1: {"hedef_toplam": 0, "hedef_tipler": {}, "gorev_kotalari": {}},
            2: {
                "hedef_toplam": 1,
                "hedef_tipler": {"hici": 1},
                "gorev_kotalari": {"AMATEM": 1},
            },
        },
        ara_gun=0,
        max_sure_saniye=2,
    )
    sonuc = solver.coz()
    assert sonuc.basarili is False
    assert sonuc.istatistikler["status"] == "MANUAL_CONFLICT"
    codes = {c["code"] for c in sonuc.istatistikler["manual_conflicts"]}
    assert "EXCLUSIVE_IHLALI" in codes or "HAVUZ_IHLALI" in codes


def test_explicit_pool_and_manual_conflicts_cannot_be_bypassed():
    gorev = SolverGorev(
        id=1,
        ad="AMATEM",
        slot_idx=0,
        base_name="AMATEM",
        exclusive=True,
        kritik=True,
        istisna_politikasi="asla",
    )
    personel = SolverPersonel(
        id=1,
        ad="A",
        mazeret_gunleri={1},
        kisitli_gorev="AMATEM",
        tasma_gorevi="AMATEM",
        yetkili_gorevler={"AMATEM"},
    )
    sonuc = NobetSolver(
        gun_sayisi=1,
        gun_tipleri={1: "hici"},
        personeller=[personel],
        gorevler=[gorev],
        gorev_havuzlari={"AMATEM": set()},
        manuel_atamalar=[SolverAtama(personel_id=1, gun=1, slot_idx=0)],
        hedefler={1: {"hedef_toplam": 1, "hedef_tipler": {"hici": 1}}},
        ara_gun=0,
        max_sure_saniye=2,
        ignore_manual_conflicts=True,
    ).coz()
    assert sonuc.basarili is False
    assert sonuc.istatistikler["status"] == "MANUAL_CONFLICT"
    codes = {item["code"] for item in sonuc.istatistikler["manual_conflicts"]}
    assert "MAZERET_GUNU" in codes
    assert "HAVUZ_IHLALI" in codes


def test_hard_together_ignores_exception_and_soft_separate_stays_soft():
    hedefler = {
        1: {"hedef_toplam": 1, "hedef_tipler": {"hici": 1}},
        2: {"hedef_toplam": 1, "hedef_tipler": {"hici": 1}},
    }
    plan = {
        "plan_hash": "strict-rules",
        "kaynak": "test",
        "olusturulan_ara_gun": 0,
        "hedefler": hedefler,
        "gun_iskeleti": {"aktif": False},
        "uygulama": {
            "yetkili": True,
            "toplam_hard": True,
            "gun_tipi_toleransi": 0,
            "gorev_kota_toleransi": 0,
            "gun_iskeleti_kullan": False,
        },
        "meta": {},
    }
    gorevler = [
        SolverGorev(id=1, ad="A1", slot_idx=0, base_name="A", bina_id="ANA"),
        SolverGorev(id=2, ad="A2", slot_idx=1, base_name="A", bina_id="ANA"),
    ]
    hard_sonuc = NobetSolver(
        gun_sayisi=1,
        gun_tipleri={1: "hici"},
        personeller=[
            SolverPersonel(id=1, ad="A"),
            SolverPersonel(id=2, ad="B", mazeret_gunleri={1}),
        ],
        gorevler=gorevler,
        kurallar=[
            SolverKural(
                tur="birlikte",
                kisiler=[1, 2],
                politika="hard",
                asla_gevsetme=True,
            )
        ],
        birlikte_istisnalari=[{"personel_id": 2, "gun": 1}],
        hedefler=hedefler,
        plan_kontrati=plan,
        ara_gun=0,
        max_sure_saniye=2,
    ).coz()
    assert hard_sonuc.basarili is False
    assert hard_sonuc.istatistikler["status"] == "INFEASIBLE"

    soft_sonuc = NobetSolver(
        gun_sayisi=1,
        gun_tipleri={1: "hici"},
        personeller=[SolverPersonel(id=1, ad="A"), SolverPersonel(id=2, ad="B")],
        gorevler=gorevler,
        kurallar=[SolverKural(tur="ayri", kisiler=[1, 2], politika="soft")],
        hedefler=hedefler,
        plan_kontrati=plan,
        ara_gun=0,
        max_sure_saniye=2,
    ).coz()
    assert soft_sonuc.basarili is True, soft_sonuc.mesaj
    assert len(soft_sonuc.atamalar) == 2, soft_sonuc.atamalar

    fail_safe_sonuc = NobetSolver(
        gun_sayisi=1,
        gun_tipleri={1: "hici"},
        personeller=[SolverPersonel(id=1, ad="A"), SolverPersonel(id=2, ad="B")],
        gorevler=gorevler,
        kurallar=[
            SolverKural(
                tur="ayri",
                kisiler=[1, 2],
                politika="soft",
                asla_gevsetme=True,
            )
        ],
        manuel_atamalar=[
            SolverAtama(personel_id=1, gun=1, slot_idx=0),
            SolverAtama(personel_id=2, gun=1, slot_idx=1),
        ],
        hedefler=hedefler,
        ara_gun=0,
        max_sure_saniye=2,
    ).coz()
    assert fail_safe_sonuc.basarili is False
    assert fail_safe_sonuc.istatistikler["status"] == "MANUAL_CONFLICT"


def test_gun_iskeleti_soft_ve_hard_semantigi():
    gun_tipleri = {1: "hici", 2: "hici"}
    personeller = [
        SolverPersonel(id=1, ad="A", mazeret_gunleri={1}),
        SolverPersonel(id=2, ad="B"),
    ]
    gorevler = [SolverGorev(id=1, ad="Acil", slot_idx=0, base_name="Acil")]
    hedefler = {
        1: {"hedef_toplam": 1, "hedef_tipler": {"hici": 1}},
        2: {"hedef_toplam": 1, "hedef_tipler": {"hici": 1}},
    }
    plan = {
        "plan_hash": "test",
        "kaynak": "test",
        "olusturulan_ara_gun": 0,
        "hedefler": hedefler,
        "gun_iskeleti": {
            "aktif": True,
            "uygulanabilir_personeller": [1],
            "personel_gunleri": {1: [1]},
            "personel_rol_gunleri": {},
        },
        "uygulama": {
            "yetkili": True,
            "toplam_hard": True,
            "gun_tipi_toleransi": 0,
            "gorev_kota_toleransi": 0,
            "gun_iskeleti_kullan": True,
            "gun_iskeleti_toleransi": 0,
            "gun_iskeleti_hard": False,
            "gun_iskeleti_sadakat_agirligi": 4000,
        },
        "meta": {},
    }

    soft = NobetSolver(
        gun_sayisi=2,
        gun_tipleri=gun_tipleri,
        personeller=personeller,
        gorevler=gorevler,
        hedefler=hedefler,
        ara_gun=0,
        max_sure_saniye=2,
        plan_kontrati=plan,
    ).coz()
    assert soft.basarili is True, soft.mesaj
    assert any(a["personel_id"] == 1 and a["gun"] == 2 for a in soft.atamalar)

    hard_plan = deepcopy(plan)
    hard_plan["uygulama"]["gun_iskeleti_hard"] = True
    hard = NobetSolver(
        gun_sayisi=2,
        gun_tipleri=gun_tipleri,
        personeller=personeller,
        gorevler=gorevler,
        hedefler=hedefler,
        ara_gun=0,
        max_sure_saniye=2,
        plan_kontrati=hard_plan,
    ).coz()
    assert hard.basarili is False
    assert hard.istatistikler["status"] == "INFEASIBLE"


def test_preflight_yetkisiz_personeli_aday_saymaz():
    """Yetki listesi, hazirlik kapasitesinde final solver ile ayni filtreyi kullanir."""
    sonuc = analyze_preflight(
        gun_sayisi=1,
        gun_tipleri={1: "hici"},
        personeller=[SolverPersonel(id=1, ad="A", yetkili_gorevler={"Baska"})],
        gorevler=[SolverGorev(id=1, ad="AMATEM", slot_idx=0, base_name="AMATEM")],
        kurallar=[],
        gorev_havuzlari={},
        manuel_atamalar=[],
        ara_gun=0,
        plan_kontrati={"hedefler": {}},
        kisitlama_istisnalari=[],
    )
    assert sonuc["ozet"]["zero_candidate"] == 1, sonuc
    assert sonuc["metrikler"]["zero_candidate_preview"][0]["rol"] == "AMATEM"
    assert any(s["kod"] == "ZERO_CANDIDATE" for s in sonuc["sorunlar"]), sonuc


def test_preflight_skoru_kapasiteyi_maskelemez():
    personeller = [SolverPersonel(id=1, ad="A", mazeret_gunleri=set())]
    gorevler = [SolverGorev(id=1, ad="Acil", slot_idx=0, base_name="Acil")]
    sonuc = analyze_preflight(
        gun_sayisi=31,
        gun_tipleri={g: "hici" for g in range(1, 32)},
        personeller=personeller,
        gorevler=gorevler,
        kurallar=[],
        gorev_havuzlari={},
        manuel_atamalar=[],
        ara_gun=2,
        plan_kontrati={"hedefler": {}},
        kisitlama_istisnalari=[],
    )
    assert sonuc["skor"] < 80, sonuc
    assert sonuc["ozet"]["rol_kapasite_eksik_rol_sayisi"] == 1
    assert sonuc["metrikler"]["kapasite"]["roller"][0]["eksik"] == 20


def test_preflight_ara_gun_istisnasi_kapasite_dp_ile_eslesir():
    """Ön hazırlık, kapasite endpoint'inin ara-gün istisnası hesabını kullanır."""
    personeller = [SolverPersonel(id=1, ad="A")]
    gorevler = [SolverGorev(id=1, ad="G", slot_idx=0, base_name="G")]
    # 1 ve 2. gün arasındaki istisna, ara_gün=2 kuralını bu çiftte açar.
    sonuc = analyze_preflight(
        gun_sayisi=2,
        gun_tipleri={1: "hici", 2: "hici"},
        personeller=personeller,
        gorevler=gorevler,
        kurallar=[],
        gorev_havuzlari={},
        manuel_atamalar=[],
        ara_gun=2,
        plan_kontrati={"hedefler": {}},
        kisitlama_istisnalari=[],
        aragun_istisnalari=[{"personel_id": 1, "gun1": 1, "gun2": 2}],
    )
    roller = sonuc["metrikler"]["kapasite"]["roller"]
    assert sonuc["metrikler"]["kapasite"]["toplam_talep"] == 2, sonuc
    assert sonuc["metrikler"]["kapasite"]["toplam_eksik"] == 0, sonuc
    assert not roller, sonuc


def test_ortak_plan_ayri_kural_hedeflerini_final_modelle_uyumlar():
    """Hedef dağıtımı hard ayrı kuralı yüzünden final modeli kilitlememeli.

    Üç gün ve iki slotta A/B aynı binada ayrı tutulur. D'nin kullanıcı kilidi
    sıfırdır. Fiziksel kapasite dolu olsa da eski hedef dağıtımı A=B=2, C=2
    üreterek A+B'yi üç günde dört kez yazmaya zorlayıp finali INFEASIBLE
    yapıyordu. Ortak hedef modeli ayrı kuralı kişi-gün düzeyinde görmeli ve
    hedefleri A=1, B=2, C=3 gibi uygulanabilir biçimde yeniden dağıtmalıdır.
    """
    from copy import deepcopy
    from kapasite import kapasite_hesapla
    from planlayici import ortak_plan_uret

    gun_tipleri = {1: "hici", 2: "hici", 3: "hici"}
    personeller = [
        SolverPersonel(id=1, ad="A"),
        SolverPersonel(id=2, ad="B"),
        SolverPersonel(id=3, ad="C"),
        SolverPersonel(id=4, ad="D"),
    ]
    gorevler = [
        SolverGorev(id=1, ad="G1", slot_idx=0, base_name="G"),
        SolverGorev(id=2, ad="G2", slot_idx=1, base_name="G"),
    ]
    kurallar = [SolverKural(tur="ayri", kisiler=[1, 2], politika="hard")]
    kilitli_hedefler = {4: {"hici": 0, "prs": 0, "cum": 0, "cmt": 0, "pzr": 0}}

    kapasite = kapasite_hesapla(
        gun_sayisi=3,
        gun_tipleri=gun_tipleri,
        personeller=deepcopy(personeller),
        slot_sayisi=2,
        gorevler=gorevler,
        kurallar=kurallar,
        ara_gun=0,
        kilitli_hedefler=kilitli_hedefler,
        max_sure_saniye=10,
    )
    assert kapasite["durum"] == "FEASIBLE", kapasite

    plan = ortak_plan_uret(
        gun_sayisi=3,
        gun_tipleri=gun_tipleri,
        personeller=personeller,
        gorevler=gorevler,
        kurallar=kurallar,
        ara_gun=0,
        kilitli_hedefler=kilitli_hedefler,
    )
    assert plan["basarili"], plan
    hedefler = plan["hedefler_map"]
    assert hedefler[4]["hedef_toplam"] == 0
    assert hedefler[1]["hedef_toplam"] + hedefler[2]["hedef_toplam"] <= 3
    assert sum(h["hedef_toplam"] for h in hedefler.values()) == 6

    sonuc = NobetSolver(
        gun_sayisi=3,
        gun_tipleri=gun_tipleri,
        personeller=personeller,
        gorevler=gorevler,
        kurallar=kurallar,
        hedefler=hedefler,
        ara_gun=0,
        plan_kontrati=plan["plan_kontrati"].to_dict(),
        max_sure_saniye=2,
    ).coz()
    assert sonuc.basarili, sonuc.mesaj
    assert sonuc.istatistikler["status"] in {"OPTIMAL", "FEASIBLE"}
    assert len(sonuc.atamalar) == 6


def test_kapasite_gun_bazli_ara_gun_fizibilitesini_kesinlestirir():
    sonuc = kapasite_hesapla(
        gun_sayisi=2,
        gun_tipleri={1: "hici", 2: "hici"},
        personeller=[
            SolverPersonel(id=1, ad="A"),
            SolverPersonel(id=2, ad="B"),
        ],
        slot_sayisi=2,
        ara_gun=1,
    )

    assert sonuc["toplam_slot"] == 4
    assert sonuc["fizibilite"]["durum"] == "INFEASIBLE"
    assert sonuc["fizibilite"]["neden"]["kod"] == "ARA_GUN_PENCERE_KAPASITE_ACIGI"
    assert sonuc["fizibilite"]["oneri"]


def test_kapasite_hard_birlikte_manuel_mazeret_cakismasini_aciklar():
    sonuc = kapasite_hesapla(
        gun_sayisi=1,
        gun_tipleri={1: "hici"},
        personeller=[
            SolverPersonel(id=1, ad="A"),
            SolverPersonel(id=2, ad="B", mazeret_gunleri={1}),
            SolverPersonel(id=3, ad="C"),
        ],
        slot_sayisi=2,
        ara_gun=0,
        manuel_atamalar=[SolverAtama(personel_id=1, gun=1, slot_idx=0)],
        birlikte_kurallar=[
            SolverKural(tur="birlikte", kisiler=[1, 2], politika="hard")
        ],
    )

    fizibilite = sonuc["fizibilite"]
    assert fizibilite["durum"] == "INFEASIBLE"
    assert fizibilite["neden"]["kod"] == "BIRLIKTE_MANUEL_MAZERET_CAKISMASI"
    assert fizibilite["neden"]["detay"]["gun"] == 1


def test_kapasite_gun_bazli_fizibilite_gecerli_senaryoyu_kabul_eder():
    sonuc = kapasite_hesapla(
        gun_sayisi=2,
        gun_tipleri={1: "hici", 2: "hici"},
        personeller=[SolverPersonel(id=pid, ad=str(pid)) for pid in range(1, 5)],
        slot_sayisi=2,
        ara_gun=1,
    )

    assert sonuc["fizibilite"]["durum"] == "FEASIBLE"
    assert sonuc["fizibilite"]["neden"] is None
    assert sonuc["durum"] == "FEASIBLE"
    assert sonuc["uygulanabilir"] is True


def test_kapasite_ara_gun_pencere_acigini_tarih_araligiyla_raporlar():
    pencere = set(range(15, 22))
    uygun_gruplar = [
        {15, 16, 17},
        {18, 19, 20},
        {21},
        set(),
    ]
    personeller = []
    for grup_idx, uygun in enumerate(uygun_gruplar):
        for kisi_idx in range(3):
            pid = grup_idx * 3 + kisi_idx + 1
            personeller.append(SolverPersonel(
                id=pid,
                ad=f"P{pid}",
                mazeret_gunleri=pencere - uygun,
            ))

    sonuc = kapasite_hesapla(
        gun_sayisi=31,
        gun_tipleri={gun: "hici" for gun in range(1, 32)},
        personeller=personeller,
        slot_sayisi=3,
        ara_gun=2,
    )

    assert sonuc["durum"] == "INFEASIBLE"
    assert sonuc["uygulanabilir"] is False
    assert sonuc["mesaj"].startswith("INFEASIBLE:")
    aciklar = sonuc["neden"]["detay"]["ara_gun_pencere_aciklari"]
    hedef = next(a for a in aciklar if a["baslangic"] == 15 and a["bitis"] == 21)
    assert hedef == {
        "baslangic": 15,
        "bitis": 21,
        "gun_sayisi": 7,
        "talep": 21,
        "ust_kapasite": 9,
        "eksik": 12,
    }


def test_kapasite_aragun_ve_birlikte_istisnalarini_uygular():
    ara_sonuc = kapasite_hesapla(
        gun_sayisi=2,
        gun_tipleri={1: "hici", 2: "hici"},
        personeller=[SolverPersonel(id=1, ad="A"), SolverPersonel(id=2, ad="B")],
        slot_sayisi=2,
        ara_gun=1,
        aragun_istisnalari=[
            {"personel_id": 1, "gun1": 1, "gun2": 2},
            {"personel_id": 2, "gun1": 1, "gun2": 2},
        ],
    )
    assert ara_sonuc["durum"] == "FEASIBLE"

    birlikte_sonuc = kapasite_hesapla(
        gun_sayisi=1,
        gun_tipleri={1: "hici"},
        personeller=[
            SolverPersonel(id=1, ad="A"),
            SolverPersonel(id=2, ad="B", mazeret_gunleri={1}),
            SolverPersonel(id=3, ad="C"),
        ],
        slot_sayisi=2,
        ara_gun=0,
        manuel_atamalar=[SolverAtama(personel_id=1, gun=1, slot_idx=0)],
        birlikte_kurallar=[
            SolverKural(tur="birlikte", kisiler=[1, 2], politika="kullanici_onayli")
        ],
        birlikte_istisnalari=[{"personel_id": 2, "gun": 1}],
    )
    assert birlikte_sonuc["durum"] == "FEASIBLE"


def test_kapasite_tam_modelde_birlikte_gorev_ailesini_dogrular():
    gorevler = [
        SolverGorev(id=1, ad="A", slot_idx=0, base_name="A"),
        SolverGorev(id=2, ad="B", slot_idx=1, base_name="B"),
    ]
    sonuc = kapasite_hesapla(
        gun_sayisi=1,
        gun_tipleri={1: "hici"},
        personeller=[SolverPersonel(id=1, ad="A"), SolverPersonel(id=2, ad="B")],
        slot_sayisi=2,
        ara_gun=0,
        gorevler=gorevler,
        kurallar=[SolverKural(tur="birlikte", kisiler=[1, 2], politika="hard")],
    )

    assert sonuc["durum"] == "INFEASIBLE"
    assert sonuc["neden"]["kod"] == "TAM_CIZELGE_KISIT_CAKISMASI"


def test_kapasite_gorev_listesini_slot_sayisina_otorite_kabul_eder():
    gorevler = [
        SolverGorev(id=1, ad="A #1", slot_idx=0, base_name="A"),
        SolverGorev(id=2, ad="A #2", slot_idx=1, base_name="A"),
    ]
    sonuc = kapasite_hesapla(
        gun_sayisi=1,
        gun_tipleri={1: "hici"},
        personeller=[SolverPersonel(id=1, ad="A"), SolverPersonel(id=2, ad="B")],
        slot_sayisi=1,
        ara_gun=0,
        gorevler=gorevler,
    )

    assert sonuc["durum"] == "FEASIBLE"
    assert sonuc["toplam_slot"] == 2


def test_kapasite_ve_cozum_soft_birlikte_grubunu_ayni_aileye_atar():
    veri = dict(
        gun_sayisi=1,
        gun_tipleri={1: "hici"},
        personeller=[SolverPersonel(id=1, ad="A"), SolverPersonel(id=2, ad="B")],
        gorevler=[
            SolverGorev(id=1, ad="Acil #1", slot_idx=0, base_name="Acil"),
            SolverGorev(id=2, ad="Acil #2", slot_idx=1, base_name="Acil"),
        ],
        ara_gun=0,
        kurallar=[SolverKural(tur="birlikte", kisiler=[1, 2], politika="soft")],
        hedefler={pid: {"hedef_toplam": 1, "hedef_tipler": {"hici": 1}} for pid in (1, 2)},
    )
    kapasite = kapasite_hesapla(slot_sayisi=2, **veri)
    assert kapasite["durum"] == "FEASIBLE", kapasite

    solver = NobetSolver(max_sure_saniye=2, **veri)
    assert solver._birlikte_tercih_hedefi([1, 2]) == 1
    sonuc = solver.coz()
    assert sonuc.basarili, sonuc.mesaj
    assert {a["personel_id"] for a in sonuc.atamalar} == {1, 2}
    assert sonuc.istatistikler["birlikte_gruplar"][0]["uyumlu_gun_sayisi"] == 1


def test_kapasite_soft_asla_gevsetme_birlikte_kuralini_hard_uygular():
    sonuc = kapasite_hesapla(
        gun_sayisi=1,
        gun_tipleri={1: "hici"},
        personeller=[
            SolverPersonel(id=1, ad="A"),
            SolverPersonel(id=2, ad="B", mazeret_gunleri={1}),
            SolverPersonel(id=3, ad="C"),
        ],
        slot_sayisi=2,
        ara_gun=0,
        manuel_atamalar=[SolverAtama(personel_id=1, gun=1, slot_idx=0)],
        birlikte_kurallar=[
            SolverKural(
                tur="birlikte", kisiler=[1, 2], politika="soft", asla_gevsetme=True
            )
        ],
    )

    assert sonuc["durum"] == "INFEASIBLE"
    assert sonuc["neden"]["kod"] == "BIRLIKTE_MANUEL_MAZERET_CAKISMASI"


def test_kapasite_tam_model_nested_kismi_cozum_ve_what_if_kaniti():
    personeller = [SolverPersonel(id=1, ad="A")]
    sonuc = kapasite_hesapla(
        gun_sayisi=2,
        gun_tipleri={1: "hici", 2: "hici"},
        personeller=personeller,
        slot_sayisi=1,
        ara_gun=1,
        max_sure_saniye=10,
    )

    assert sonuc["durum"] == "INFEASIBLE"
    assert sonuc["tam_doluluk_mumkun"] is False
    kismi = sonuc["kismi_cozum"]
    assert kismi["solver_status"] == "OPTIMAL", kismi
    assert kismi["optimum_kanitlandi"] is True
    assert kismi["doldurulan_slot"] == 1
    assert kismi["toplam_slot"] == 2
    assert kismi["bos_slot"] == 1
    assert kismi["minimum_bosluk_alt_siniri"] == 1
    assert kismi["objective_bound"] == 1
    assert len(kismi["atamalar"]) == 1
    assert len(kismi["bos_slot_detaylari"]) == 1
    assert sonuc["fizibilite"]["kismi_cozum"] == kismi

    senaryolar = sonuc["teshis"]["karsi_olgusal_oneriler"]
    ara = next(s for s in senaryolar if s["tur"] == "ara_gun_azalt")
    assert ara["solver_status"] == "OPTIMAL", ara
    assert ara["bos_slot"] == 0
    assert ara["delta_bos_slot"] == 1
    assert ara["delta_kanitlandi"] is True
    assert ara["tam_doluluk_saglandi"] is True
    assert ara["otomatik_uygulandi"] is False


def test_kapasite_what_if_mazereti_salt_okunur_dogrular():
    personel = SolverPersonel(id=1, ad="Ayşe", mazeret_gunleri={1})
    sonuc = kapasite_hesapla(
        gun_sayisi=1,
        gun_tipleri={1: "hici"},
        personeller=[personel],
        slot_sayisi=1,
        ara_gun=0,
        max_sure_saniye=8,
    )

    assert sonuc["durum"] == "INFEASIBLE"
    senaryolar = sonuc["teshis"]["karsi_olgusal_oneriler"]
    mazeret = next(s for s in senaryolar if s["tur"] == "mazeret_kaldir")
    assert mazeret["bos_slot"] == 0, mazeret
    assert mazeret["tam_doluluk_saglandi"] is True
    assert mazeret["optimum_kanitlandi"] is True
    assert personel.mazeret_gunleri == {1}  # what-if gerçek veriyi değiştirmez


def test_kapasite_what_if_gorev_havuzu_adayini_salt_okunur_dogrular():
    havuzlar = {"Ambulans": set()}
    sonuc = kapasite_hesapla(
        gun_sayisi=1,
        gun_tipleri={1: "hici"},
        personeller=[SolverPersonel(id=1, ad="Mehmet")],
        slot_sayisi=1,
        ara_gun=0,
        gorevler=[
            SolverGorev(id=1, ad="Ambulans", slot_idx=0, base_name="Ambulans")
        ],
        gorev_havuzlari=havuzlar,
        max_sure_saniye=8,
    )

    assert sonuc["durum"] == "INFEASIBLE"
    havuz = next(
        s for s in sonuc["teshis"]["karsi_olgusal_oneriler"]
        if s["tur"] == "havuz_ekle"
    )
    assert havuz["bos_slot"] == 0, havuz
    assert havuz["tam_doluluk_saglandi"] is True
    assert havuz["optimum_kanitlandi"] is True
    assert havuzlar == {"Ambulans": set()}  # gerçek havuz salt-okunur kalır


def test_kapasite_cakisan_aragun_istisnalarinda_pencereyi_sisirmez():
    sonuc = gun_bazli_fizibilite_kontrolu(
        gun_sayisi=3,
        personeller=[SolverPersonel(id=1, ad="A")],
        slot_sayisi=1,
        ara_gun=2,
        aragun_istisnalari=[
            {"personel_id": 1, "gun1": 1, "gun2": 2},
            {"personel_id": 1, "gun1": 2, "gun2": 3},
        ],
        max_sure_saniye=2,
    )

    assert sonuc["durum"] == "INFEASIBLE"
    aciklar = sonuc["neden"]["detay"]["ara_gun_pencere_aciklari"]
    tum_pencere = next(a for a in aciklar if a["baslangic"] == 1 and a["bitis"] == 3)
    assert tum_pencere["ust_kapasite"] == 2, tum_pencere
    assert tum_pencere["eksik"] == 1


def test_kapasite_tam_model_statusu_feasible_ile_unknownu_ayirir():
    class FeasiblePartialSolver:
        def __init__(self, *args, **kwargs):
            pass

        def tam_doluluk_fizibilitesi(self, max_sure_saniye=1):
            return SolverSonuc(False, [], {"status": "INFEASIBLE"}, 1, "infeasible")

        def minimum_bosluk_coz(self, max_sure_saniye=1):
            return SolverSonuc(True, [{"gun": 1, "slot_idx": 0, "personel_id": 1}], {
                "status": "FEASIBLE",
                "minimum_bosluk_status": "FEASIBLE",
                "bulunan_bosluk": 1,
                "bos_slot_sayisi": 1,
                "minimum_bosluk_alt_siniri": 0,
                "objective_bound": 0,
                "optimum_kanitlandi": False,
                "bos_slot_aciklamalari": [],
                "takas_onerileri": [],
            }, 1, "partial")

        def diagnose_tam_doluluk_with_unsat_core(self, max_sure_saniye=1):
            return {"status": "INFEASIBLE", "core_groups": []}

    with patch("ortools_solver.NobetSolver", FeasiblePartialSolver):
        feasible = kapasite_hesapla(
            gun_sayisi=2,
            gun_tipleri={1: "hici", 2: "hici"},
            personeller=[SolverPersonel(id=1, ad="A")],
            slot_sayisi=1,
            ara_gun=0,
            max_sure_saniye=5,
        )
    assert feasible["durum"] == "INFEASIBLE"
    assert feasible["kismi_cozum"]["solver_status"] == "FEASIBLE"
    assert feasible["kismi_cozum"]["optimum_kanitlandi"] is False
    assert feasible["kismi_cozum"]["kesinlik"] == "BULUNAN_EN_IYI"

    class UnknownSolver(FeasiblePartialSolver):
        def tam_doluluk_fizibilitesi(self, max_sure_saniye=1):
            return SolverSonuc(False, [], {"status": "UNKNOWN"}, 1, "unknown")

    with patch("ortools_solver.NobetSolver", UnknownSolver):
        unknown = kapasite_hesapla(
            gun_sayisi=2,
            gun_tipleri={1: "hici", 2: "hici"},
            personeller=[SolverPersonel(id=1, ad="A")],
            slot_sayisi=1,
            ara_gun=0,
            max_sure_saniye=5,
        )
    assert unknown["durum"] == "UNKNOWN"
    assert unknown["tam_doluluk_mumkun"] is None
    assert unknown["kismi_cozum"]["solver_status"] == "FEASIBLE"
    assert unknown["kismi_cozum"]["bos_slot"] == 1
    assert unknown["kismi_cozum"]["optimum_kanitlandi"] is False

    class UnknownThenFullWitness(FeasiblePartialSolver):
        def tam_doluluk_fizibilitesi(self, max_sure_saniye=1):
            return SolverSonuc(False, [], {"status": "UNKNOWN"}, 1, "unknown")

        def minimum_bosluk_coz(self, max_sure_saniye=1):
            return SolverSonuc(True, [
                {"gun": 1, "slot_idx": 0, "personel_id": 1},
                {"gun": 2, "slot_idx": 0, "personel_id": 1},
            ], {
                "status": "FEASIBLE",
                "minimum_bosluk_status": "FEASIBLE",
                "bulunan_bosluk": 0,
                "bos_slot_sayisi": 0,
                "minimum_bosluk_alt_siniri": 0,
                "objective_bound": 0,
                "optimum_kanitlandi": True,
            }, 1, "full witness")

    with patch("ortools_solver.NobetSolver", UnknownThenFullWitness):
        witness = kapasite_hesapla(
            gun_sayisi=2,
            gun_tipleri={1: "hici", 2: "hici"},
            personeller=[SolverPersonel(id=1, ad="A")],
            slot_sayisi=1,
            ara_gun=0,
            max_sure_saniye=5,
        )
    assert witness["durum"] == "FEASIBLE"
    assert witness["tam_doluluk_mumkun"] is True

    class UnknownThenOptimalGap(UnknownThenFullWitness):
        def minimum_bosluk_coz(self, max_sure_saniye=1):
            return SolverSonuc(True, [{"gun": 1, "slot_idx": 0, "personel_id": 1}], {
                "status": "OPTIMAL",
                "minimum_bosluk_status": "OPTIMAL",
                "bulunan_bosluk": 1,
                "bos_slot_sayisi": 1,
                "minimum_bosluk_alt_siniri": 1,
                "objective_bound": 1,
                "optimum_kanitlandi": True,
                "bos_slot_aciklamalari": [],
                "takas_onerileri": [],
            }, 1, "optimal gap")

    with patch("ortools_solver.NobetSolver", UnknownThenOptimalGap):
        proven_gap = kapasite_hesapla(
            gun_sayisi=2,
            gun_tipleri={1: "hici", 2: "hici"},
            personeller=[SolverPersonel(id=1, ad="A")],
            slot_sayisi=1,
            ara_gun=0,
            max_sure_saniye=5,
        )
    assert proven_gap["durum"] == "INFEASIBLE"
    assert proven_gap["tam_doluluk_mumkun"] is False
    assert proven_gap["kismi_cozum"]["optimum_kanitlandi"] is True


def test_kapasite_manuel_hard_cakismada_kural_atlamaz():
    manuel = [
        SolverAtama(personel_id=1, gun=1, slot_idx=0),
        SolverAtama(personel_id=2, gun=1, slot_idx=0),
    ]
    sonuc = kapasite_hesapla(
        gun_sayisi=1,
        gun_tipleri={1: "hici"},
        personeller=[SolverPersonel(id=1, ad="A"), SolverPersonel(id=2, ad="B")],
        slot_sayisi=1,
        ara_gun=0,
        manuel_atamalar=manuel,
        max_sure_saniye=8,
    )
    assert sonuc["durum"] == "INFEASIBLE"
    assert sonuc["neden"]["kod"] == "MANUEL_ATAMA_CAKISMASI"
    assert sonuc["kismi_cozum"] is None
    assert sonuc["teshis"]["kismi_cozum_engeli"] == "MANUEL_ATAMA_CAKISMASI"
    senaryolar = sonuc["teshis"]["karsi_olgusal_oneriler"]
    kaldir = next(s for s in senaryolar if s["tur"] == "manuel_atama_kaldir")
    assert kaldir["bos_slot"] == 0, kaldir
    assert kaldir["tam_doluluk_saglandi"] is True
    assert kaldir["otomatik_uygulandi"] is False
    assert kaldir["kapsam"]["kilitli_hedefler"] == "DAHIL"
    assert kaldir["minimum_duzeltme_kanitlandi"] is False
    assert len(manuel) == 2  # analiz gerçek manuel kayıtları değiştirmez


def test_kapasite_manuel_what_if_yalniz_ilgili_ve_iyilestiren_kaydi_gosterir():
    manuel = [
        SolverAtama(personel_id=1, gun=1, slot_idx=0),
        SolverAtama(personel_id=2, gun=1, slot_idx=0),
        # Çakışmayla ilgisiz, geçerli kayıt korunmalı ve aday olmamalı.
        SolverAtama(personel_id=3, gun=2, slot_idx=0),
    ]
    sonuc = kapasite_hesapla(
        gun_sayisi=2,
        gun_tipleri={1: "hici", 2: "hici"},
        personeller=[
            SolverPersonel(id=1, ad="A"),
            SolverPersonel(id=2, ad="B"),
            SolverPersonel(id=3, ad="C"),
        ],
        slot_sayisi=1,
        ara_gun=0,
        manuel_atamalar=manuel,
        max_sure_saniye=8,
    )
    senaryolar = sonuc["teshis"]["karsi_olgusal_oneriler"]
    assert senaryolar, sonuc
    assert all(s["tur"] == "manuel_atama_kaldir" for s in senaryolar)
    assert all(s["degisiklik"]["manuel_atama_index"] in {0, 1} for s in senaryolar)
    assert all(s["bos_slot"] == 0 for s in senaryolar)
    assert all(s["minimum_duzeltme_kanitlandi"] is False for s in senaryolar)
    assert len(manuel) == 3


def test_kapasite_manuel_what_if_ortak_cakisma_nedenini_once_dener():
    """İki çakışmayı birden gideren üçüncü kayıt, iki senaryo limitine takılmaz."""
    manuel = [
        SolverAtama(personel_id=1, gun=1, slot_idx=0),
        SolverAtama(personel_id=2, gun=1, slot_idx=1),
        SolverAtama(personel_id=3, gun=1, slot_idx=0),
        # Raporlanan çakışmalarla ilgisiz kayıt hiçbir zaman aday olmamalı.
        SolverAtama(personel_id=4, gun=2, slot_idx=0),
    ]
    sonuc = kapasite_hesapla(
        gun_sayisi=2,
        gun_tipleri={1: "hici", 2: "hici"},
        personeller=[SolverPersonel(id=i, ad=f"P{i}") for i in range(1, 5)],
        slot_sayisi=2,
        ara_gun=0,
        manuel_atamalar=manuel,
        kurallar=[SolverKural(
            tur="ayri", kisiler=[2, 3], politika="hard", asla_gevsetme=True,
        )],
        max_sure_saniye=8,
    )

    assert sonuc["durum"] == "INFEASIBLE", sonuc
    conflicts = sonuc["neden"]["detay"]["manual_conflicts"]
    assert {c["code"] for c in conflicts} >= {
        "AYNI_SLOT_CIFT_ATAMA", "AYRI_KURALI_IHLALI",
    }, conflicts
    senaryolar = sonuc["teshis"]["karsi_olgusal_oneriler"]
    assert [s["degisiklik"]["manuel_atama_index"] for s in senaryolar] == [2], senaryolar
    assert senaryolar[0]["bos_slot"] == 0
    assert senaryolar[0]["onceki_bos_slot"] is None
    assert senaryolar[0]["delta_kanitlandi"] is False


def test_kapasite_what_if_iyilestirmeyen_senaryoyu_sunmaz():
    class IyilestirmeyenWhatIfSolver:
        call_count = 0

        def __init__(self, *args, **kwargs):
            pass

        def tam_doluluk_fizibilitesi(self, max_sure_saniye=1):
            return SolverSonuc(False, [], {"status": "INFEASIBLE"}, 1, "infeasible")

        def minimum_bosluk_coz(self, max_sure_saniye=1):
            type(self).call_count += 1
            return SolverSonuc(True, [{"gun": 1, "slot_idx": 0, "personel_id": 1}], {
                "status": "OPTIMAL",
                "minimum_bosluk_status": "OPTIMAL",
                "bulunan_bosluk": 1,
                "bos_slot_sayisi": 1,
                "minimum_bosluk_alt_siniri": 1,
                "objective_bound": 1,
                "optimum_kanitlandi": True,
                "bos_slot_aciklamalari": [{
                    "gun": 2, "slot_idx": 0, "gorev": "Nöbetçi 1",
                    "sebep_sayilari": {"ara_gun": 1},
                }],
                "takas_onerileri": [],
            }, 1, "same gap")

        def diagnose_tam_doluluk_with_unsat_core(self, max_sure_saniye=1):
            return {"status": "INFEASIBLE", "core_groups": []}

    with patch("ortools_solver.NobetSolver", IyilestirmeyenWhatIfSolver):
        sonuc = kapasite_hesapla(
            gun_sayisi=2,
            gun_tipleri={1: "hici", 2: "hici"},
            personeller=[SolverPersonel(id=1, ad="A")],
            slot_sayisi=1,
            ara_gun=1,
            max_sure_saniye=8,
        )
    assert sonuc["durum"] == "INFEASIBLE"
    assert sonuc["teshis"]["karsi_olgusal_oneriler"] == []


def test_kapasite_what_if_feasible_etkiyi_kanit_diye_sunmaz_unknownu_eler():
    class SenaryoSolver:
        def __init__(self, sonuc):
            self.sonuc = sonuc

        def minimum_bosluk_coz(self, max_sure_saniye=1):
            return self.sonuc

    feasible = SolverSonuc(True, [
        {"gun": 1, "slot_idx": 0, "personel_id": 1},
        {"gun": 2, "slot_idx": 0, "personel_id": 1},
    ], {
        "status": "FEASIBLE",
        "minimum_bosluk_status": "FEASIBLE",
        "bulunan_bosluk": 1,
        "objective_bound": 0,
        "minimum_bosluk_alt_siniri": 0,
        "optimum_kanitlandi": False,
    }, 1, "incumbent")
    unknown = SolverSonuc(True, [
        {"gun": 1, "slot_idx": 0, "personel_id": 1},
        {"gun": 2, "slot_idx": 0, "personel_id": 1},
        {"gun": 3, "slot_idx": 0, "personel_id": 1},
    ], {
        "status": "UNKNOWN",
        "minimum_bosluk_status": "UNKNOWN",
        "bulunan_bosluk": 0,
        "optimum_kanitlandi": False,
    }, 1, "unknown")
    siradaki = iter([SenaryoSolver(feasible), SenaryoSolver(unknown)])
    gorulen_kwargs = []

    def solver_uret(**kwargs):
        gorulen_kwargs.append(kwargs)
        return next(siradaki)

    kilitler = {1: {"hici": 2}}
    solver_kwargs = {
        "gun_sayisi": 3,
        "gun_tipleri": {1: "hici", 2: "hici", 3: "hici"},
        "personeller": [SolverPersonel(id=1, ad="A")],
        "gorevler": [SolverGorev(id=1, ad="R", slot_idx=0, base_name="R")],
        "kurallar": [],
        "gorev_havuzlari": {},
        "kisitlama_istisnalari": [],
        "birlikte_istisnalari": [],
        "aragun_istisnalari": [],
        "kilitli_hedefler": kilitler,
        "manuel_atamalar": [],
        "ara_gun": 2,
        "max_sure_saniye": 1,
        "kurum_profili": "genel",
    }
    adaylar = [
        {"id": "feasible", "tur": "ara_gun_azalt", "degisiklik": {"yeni_ara_gun": 1}},
        {"id": "unknown", "tur": "ara_gun_azalt", "degisiklik": {"yeni_ara_gun": 0}},
    ]

    with patch("kapasite._kapasite_solver_olustur", side_effect=solver_uret):
        sonuclar = _what_if_senaryolari_coz(
            adaylar=adaylar,
            baseline={"bos_slot": 2, "optimum_kanitlandi": True},
            deadline=None,
            solver_kwargs=solver_kwargs,
        )

    assert [s["id"] for s in sonuclar] == ["feasible"], sonuclar
    assert sonuclar[0]["delta_bos_slot"] == 1
    assert sonuclar[0]["solver_status"] == "FEASIBLE"
    assert sonuclar[0]["optimum_kanitlandi"] is False
    assert sonuclar[0]["delta_kanitlandi"] is False
    assert sonuclar[0]["minimum_duzeltme_kanitlandi"] is False
    assert all(k["kilitli_hedefler"] == kilitler for k in gorulen_kwargs)
    assert solver_kwargs["kilitli_hedefler"] == kilitler

    kotulesen = SolverSonuc(True, [], {
        "status": "OPTIMAL",
        "minimum_bosluk_status": "OPTIMAL",
        "bulunan_bosluk": 3,
        "objective_bound": 3,
        "minimum_bosluk_alt_siniri": 3,
        "optimum_kanitlandi": True,
    }, 1, "worse")
    with patch(
        "kapasite._kapasite_solver_olustur",
        return_value=SenaryoSolver(kotulesen),
    ):
        kotulesen_sonuclar = _what_if_senaryolari_coz(
            adaylar=[adaylar[0]],
            baseline={"bos_slot": 2, "optimum_kanitlandi": True},
            deadline=None,
            solver_kwargs=solver_kwargs,
        )
    assert kotulesen_sonuclar == []

    # Baseline ölçülemiyorsa, non-manuel pozitif-boşluk incumbent'ı iyileşme
    # diye sunulamaz; yalnız tam-doluluk tanığı veya manuel hard çakışmanın ilk
    # geçerli çözümü bu özel durumda anlamlıdır.
    with patch(
        "kapasite._kapasite_solver_olustur",
        return_value=SenaryoSolver(feasible),
    ):
        olculemeyen_sonuclar = _what_if_senaryolari_coz(
            adaylar=[adaylar[0]],
            baseline={"bos_slot": None, "optimum_kanitlandi": False},
            deadline=None,
            solver_kwargs=solver_kwargs,
        )
    assert olculemeyen_sonuclar == []


def test_kapasite_kilitli_hedefleri_tam_modelde_hard_uygular():
    sonuc = kapasite_hesapla(
        gun_sayisi=1,
        gun_tipleri={1: "hici"},
        personeller=[SolverPersonel(id=1, ad="A")],
        slot_sayisi=1,
        ara_gun=0,
        kilitli_hedefler={1: {"hici": 0}},
        max_sure_saniye=8,
    )
    assert sonuc["durum"] == "INFEASIBLE"
    assert sonuc["kapsam"]["kilitli_hedefler"] == "DAHIL"
    assert sonuc["kapsam"]["kilitli_hedef_sayisi"] == 1
    assert sonuc["kismi_cozum"]["bos_slot"] == 1
    assert sonuc["kismi_cozum"]["optimum_kanitlandi"] is True
    core = sonuc["teshis"]["unsat_core_bilgisi"]
    assert core["minimum_duzeltme_kanitlandi"] is False


def test_kapasite_kilitli_hedef_what_ifler_tarafindan_sessizce_gevsetilmez():
    sonuc = kapasite_hesapla(
        gun_sayisi=2,
        gun_tipleri={1: "hici", 2: "hici"},
        personeller=[
            SolverPersonel(id=1, ad="A"),
            SolverPersonel(id=2, ad="B"),
        ],
        slot_sayisi=1,
        ara_gun=1,
        kilitli_hedefler={1: {"hici": 0}},
        max_sure_saniye=10,
    )
    assert sonuc["durum"] == "INFEASIBLE"
    assert all(
        s["kapsam"]["kilitli_hedefler"] == "DAHIL"
        for s in sonuc["teshis"]["karsi_olgusal_oneriler"]
    )


def test_kapasite_plan_kontrati_final_hedeflerini_fizibiliteye_katar():
    """Hazırlık modeli final plan kontratını yok sayıp fiziksel FEASIBLE diyemez."""
    hedefler = {
        1: {
            "hedef_toplam": 0,
            "hedef_tipler": {"hici": 0, "prs": 0, "cum": 0, "cmt": 0, "pzr": 0},
            "gorev_kotalari": {"R": 0},
        }
    }
    plan_kontrati = {
        "plan_hash": "regresyon-plan",
        "kaynak": "regresyon",
        "olusturulan_ara_gun": 0,
        "hedefler": hedefler,
        "uygulama": {
            "yetkili": True,
            "toplam_hard": True,
            "gun_tipi_toleransi": 0,
            "gorev_kota_toleransi": 0,
        },
        "gun_iskeleti": {"aktif": False},
    }
    sonuc = kapasite_hesapla(
        gun_sayisi=1,
        gun_tipleri={1: "hici"},
        personeller=[SolverPersonel(id=1, ad="A")],
        slot_sayisi=1,
        gorevler=[SolverGorev(id=1, ad="R", slot_idx=0, base_name="R")],
        ara_gun=0,
        hedefler=hedefler,
        plan_kontrati=plan_kontrati,
        max_sure_saniye=8,
    )

    assert sonuc["durum"] == "INFEASIBLE", sonuc
    assert sonuc["kapsam"]["otomatik_plan_hedefleri"] == "KULLANILDI"
    assert sonuc["kapsam"]["plan_kontrati"] == "DAHIL"
    assert sonuc["kapsam"]["plan_hash"] == "regresyon-plan"


def test_kapasite_gecersiz_slot_ve_ara_gun_degerlerini_reddeder():
    for slot_sayisi, ara_gun in [(0, 0), (1, -1)]:
        try:
            kapasite_hesapla(
                gun_sayisi=1,
                gun_tipleri={1: "hici"},
                personeller=[SolverPersonel(id=1, ad="A")],
                slot_sayisi=slot_sayisi,
                ara_gun=ara_gun,
            )
        except ValueError:
            pass
        else:
            raise AssertionError("Geçersiz kapasite parametresi kabul edildi")


def test_log_redaction_and_utf8_chunks():
    payload = {"ad": "Ayse Kaya", "mesaj": "Ayse Kaya icin çözüm", "veri": "ş" * 100}
    redacted = _redact(payload, {"Ayse Kaya": "P001"})
    assert redacted["ad"] == "P001"
    assert redacted["mesaj"] == "P001 icin çözüm"

    chunks = _chunk_json(payload, chunk_size=37)
    assert all(len(chunk.encode("utf-8")) <= 37 for chunk in chunks)
    assert json.loads("".join(chunks)) == payload


def test_plan_hash_changes_with_relaxation():
    plan = {
        "plan_hash": "old",
        "kaynak": "test",
        "olusturulan_ara_gun": 2,
        "hedefler": {1: {"hedef_toplam": 1, "hedef_tipler": {"hici": 1}}},
        "gun_iskeleti": {"aktif": False},
        "uygulama": {"toplam_hard": True},
        "meta": {},
    }
    ilk = plan_kontrati_hash_yenile(plan)
    gevsek = dict(ilk)
    gevsek["uygulama"] = {"toplam_hard": False}
    ikinci = plan_kontrati_hash_yenile(gevsek)
    assert ilk["plan_hash"] != ikinci["plan_hash"]


def test_detay_cozum_sure_adaptif():
    # Performans: detay adalet geçişi süre bütçesi örnek boyutuyla ölçeklenir.
    # Küçük örnekler tabanı kullanır (mevcut davranış korunur); büyük örnekler
    # tavana kadar daha fazla süre alır (50×31×6 timeout riski azalır).
    def _yap(n_personel, gun):
        gt = {g: "hici" for g in range(1, gun + 1)}
        pers = [SolverPersonel(id=i, ad=f"P{i}") for i in range(1, n_personel + 1)]
        gor = [SolverGorev(id=1, ad="A", slot_idx=0, base_name="A")]
        return HedefHesaplayici(
            gun_sayisi=gun, gun_tipleri=gt, personeller=pers, gorevler=gor, ara_gun=2
        )

    kucuk = _yap(3, 4)._detay_cozum_sure_saniye()
    buyuk = _yap(50, 31)._detay_cozum_sure_saniye()
    devasa = _yap(200, 31)._detay_cozum_sure_saniye()

    assert kucuk == HedefHesaplayici.DETAY_SURE_TABAN
    assert kucuk < buyuk <= HedefHesaplayici.DETAY_SURE_TAVAN
    assert devasa >= buyuk
    assert devasa == HedefHesaplayici.DETAY_SURE_TAVAN


def test_kilitli_hucre_atamalari_kismi_cozum():
    # Kısmi yeniden çözüm: önceki çözüm + kilit seçiminden sabitlenecek hücreler.
    from planlayici import kilitli_hucre_atamalari

    onceki = [
        {"personel_id": 1, "gun": 1, "slot_idx": 0, "gorev_base": "A"},
        {"personel_id": 2, "gun": 1, "slot_idx": 1, "gorev_base": "B"},
        {"personel_id": 3, "gun": 5, "slot_idx": 0, "gorev_base": "A"},
        {"personel_id": 4, "gun": 8, "slot_idx": 1, "gorev_base": "B"},
    ]

    # Kilit yoksa boş (davranış değişmez).
    assert kilitli_hucre_atamalari(onceki, []) == []
    assert kilitli_hucre_atamalari([], [{"tur": "hucre", "gun": 1, "slot_idx": 0}]) == []

    # Tek hücre kilidi.
    tek = kilitli_hucre_atamalari(onceki, [{"tur": "hucre", "gun": 1, "slot_idx": 0}])
    assert [(a.personel_id, a.gun, a.slot_idx) for a in tek] == [(1, 1, 0)]

    # Hafta (gün aralığı) kilidi: gün 1..5 arası tüm hücreler.
    hafta = kilitli_hucre_atamalari(
        onceki, [{"tur": "hafta", "gun_baslangic": 1, "gun_bitis": 5}]
    )
    assert {(a.gun, a.slot_idx) for a in hafta} == {(1, 0), (1, 1), (5, 0)}

    # Görev kilidi (slot_idx ile): slot 1'in tüm günleri.
    gorev_slot = kilitli_hucre_atamalari(onceki, [{"tur": "gorev", "slot_idx": 1}])
    assert {(a.gun, a.slot_idx) for a in gorev_slot} == {(1, 1), (8, 1)}

    # Görev kilidi (ad ile): base "A" olan tüm hücreler.
    gorev_ad = kilitli_hucre_atamalari(onceki, [{"tur": "gorev", "gorev": "A"}])
    assert {(a.gun, a.slot_idx) for a in gorev_ad} == {(1, 0), (5, 0)}

    # Personel kilidi: 4 numaranın tüm nöbetleri.
    kisi = kilitli_hucre_atamalari(onceki, [{"tur": "personel", "personel_id": 4}])
    assert [(a.personel_id, a.gun, a.slot_idx) for a in kisi] == [(4, 8, 1)]

    # Çakışan kilitler tekilleştirilir (hücre + hafta aynı hücreyi kapsar).
    karisik = kilitli_hucre_atamalari(
        onceki,
        [{"tur": "hucre", "gun": 1, "slot_idx": 0},
         {"tur": "hafta", "gun_baslangic": 1, "gun_bitis": 1}],
    )
    assert {(a.gun, a.slot_idx) for a in karisik} == {(1, 0), (1, 1)}
    assert len(karisik) == 2  # (1,0) iki kez eşleşse de tek kayıt

    # camelCase toleransı (frontend alan adları).
    camel = kilitli_hucre_atamalari(
        [{"personelId": 9, "gun": 2, "slotIdx": 0}],
        [{"tur": "hucre", "gun": 2, "slotIdx": 0}],
    )
    assert [(a.personel_id, a.gun, a.slot_idx) for a in camel] == [(9, 2, 0)]


def test_plan_hash_bayat_kontrolu():
    # Optimistik eşzamanlılık: gönderilen planHash güncel planla uyuşmuyorsa
    # (girdi değişmiş) bayat sayılır → nobet_coz 409 döner.
    from planlayici import plan_hash_bayat_mi

    # İlk çalıştırma / eksik hash → bayat değil (hash göndermeyen istemci korunur).
    assert plan_hash_bayat_mi(None, "H2") is False
    assert plan_hash_bayat_mi("", "H2") is False
    assert plan_hash_bayat_mi("H1", None) is False
    assert plan_hash_bayat_mi("H1", "") is False
    # Aynı hash → güncel.
    assert plan_hash_bayat_mi("H1", "H1") is False
    # Farklı dolu hash → bayat.
    assert plan_hash_bayat_mi("H1", "H2") is True
    # Tip toleransı (int/str karışık gelebilir).
    assert plan_hash_bayat_mi(123, "123") is False
    assert plan_hash_bayat_mi(123, "456") is True


def test_explicit_strict_policy_blocks_plan_relaxation():
    gun_tipleri, personeller, gorevler, hedefler = _minimal_veri()

    class InfeasibleSolver:
        calls = 0

        def __init__(self, **kwargs):
            type(self).calls += 1

        def coz(self):
            return SolverSonuc(
                False, [], {"status": "INFEASIBLE"}, 1, "infeasible"
            )

        def _build_feasibility_diagnostics(self):
            return {}

        def _diagnose_infeasible(self, diagnostics):
            return []

        def diagnose_with_unsat_core(self, max_sure_saniye):
            return {}

        def _build_feasibility_diagnostics(self):
            return {}

        def _diagnose_infeasible(self, diagnostics):
            return []

        def diagnose_with_unsat_core(self, max_sure_saniye):
            return {}

    plan = {
        "plan_hash": "strict",
        "kaynak": "test",
        "olusturulan_ara_gun": 1,
        "hedefler": hedefler,
        "gun_iskeleti": {"aktif": False},
        "uygulama": {
            "yetkili": True,
            "toplam_hard": True,
            "gun_tipi_toleransi": 0,
            "gorev_kota_toleransi": 0,
        },
        "meta": {},
    }
    with patch("solve_strategy.NobetSolver", InfeasibleSolver):
        sonuc, gevsetme, teshis, _ = solve_with_diagnostics(
            gun_sayisi=2,
            gun_tipleri=gun_tipleri,
            personeller=personeller,
            gorevler=gorevler,
            kurallar=[],
            gorev_havuzlari={},
            kisitlama_istisnalari=[],
            birlikte_istisnalari=[],
            aragun_istisnalari=[],
            manuel_atamalar=[],
            hedefler=hedefler,
            ara_gun=1,
            max_sure=2,
            yil=2026,
            ay=7,
            resmi_tatiller=[],
            data={
                "sozlesmeSurumu": 2,
                "tamirPolitikasi": {
                    "mod": "strict",
                    "otomatikGevsetme": False,
                },
            },
            plan_kontrati=plan,
        )
    assert InfeasibleSolver.calls == 1
    assert sonuc.basarili is False
    assert gevsetme.get("plan_gevsetildi") is not True
    assert teshis.get("tamir_politikasi", {}).get("plan_gevsetme_izinli") is False

    InfeasibleSolver.calls = 0
    with patch("solve_strategy.NobetSolver", InfeasibleSolver):
        _, kilit_gevsetme, _, _ = solve_with_diagnostics(
            gun_sayisi=2,
            gun_tipleri=gun_tipleri,
            personeller=personeller,
            gorevler=gorevler,
            kurallar=[],
            gorev_havuzlari={},
            kisitlama_istisnalari=[],
            birlikte_istisnalari=[],
            aragun_istisnalari=[],
            manuel_atamalar=[],
            hedefler=hedefler,
            ara_gun=1,
            max_sure=2,
            yil=2026,
            ay=7,
            resmi_tatiller=[],
            data={
                "kilitliHedefler": {"1": {"hici": 1}},
                "tamirPolitikasi": {
                    "mod": "tamir",
                    "otomatikGevsetme": True,
                },
            },
            plan_kontrati=plan,
        )
    assert InfeasibleSolver.calls == 1
    assert kilit_gevsetme.get("plan_gevsetildi") is not True


def test_explicit_strict_partial_result_is_not_success():
    gun_tipleri, personeller, gorevler, hedefler = _minimal_veri()

    class PartialSolver:
        calls = 0

        def __init__(self, **kwargs):
            type(self).calls += 1

        def coz(self):
            return SolverSonuc(
                True,
                [{"gun": 1, "slot_idx": 0, "personel_id": 1}],
                {
                    "status": "OPTIMAL",
                    "toplam_slot": 2,
                    "bos_slot_sayisi": 1,
                    "doluluk_yuzde": 50.0,
                },
                1,
                "partial",
            )

    with patch("solve_strategy.NobetSolver", PartialSolver):
        sonuc, _, teshis, _ = solve_with_diagnostics(
            gun_sayisi=2,
            gun_tipleri=gun_tipleri,
            personeller=personeller,
            gorevler=gorevler,
            kurallar=[],
            gorev_havuzlari={},
            kisitlama_istisnalari=[],
            birlikte_istisnalari=[],
            aragun_istisnalari=[],
            manuel_atamalar=[],
            hedefler=hedefler,
            ara_gun=1,
            max_sure=2,
            yil=2026,
            ay=7,
            resmi_tatiller=[],
            data={
                "sozlesmeSurumu": 2,
                "tamirPolitikasi": {
                    "mod": "strict",
                    "otomatikGevsetme": False,
                    "araGunAzaltma": "otomatik",
                },
            },
        )
    assert PartialSolver.calls == 1
    assert sonuc.basarili is False
    assert sonuc.istatistikler["status"] == "PARTIAL_REPAIR_REQUIRED"
    assert len(sonuc.atamalar) == 1
    assert teshis["onay_bekleyen_oneriler"][0]["aksiyon"] == "ara_gun_azalt"


def test_unknown_does_not_relax_rules():
    gun_tipleri, personeller, gorevler, hedefler = _minimal_veri()

    class UnknownSolver:
        calls = 0

        def __init__(self, **kwargs):
            type(self).calls += 1

        def coz(self):
            return SolverSonuc(False, [], {"status": "UNKNOWN", "timeout_olasi": True}, 1, "unknown")

    with patch("solve_strategy.NobetSolver", UnknownSolver):
        sonuc, gevsetme, teshis, _ = solve_with_diagnostics(
            gun_sayisi=2,
            gun_tipleri=gun_tipleri,
            personeller=personeller,
            gorevler=gorevler,
            kurallar=[],
            gorev_havuzlari={},
            kisitlama_istisnalari=[],
            birlikte_istisnalari=[],
            aragun_istisnalari=[],
            manuel_atamalar=[],
            hedefler=hedefler,
            ara_gun=1,
            max_sure=1,
            yil=2026,
            ay=7,
            resmi_tatiller=[],
            data={},
        )
    assert UnknownSolver.calls == 1
    assert sonuc.istatistikler["status"] == "UNKNOWN"
    assert gevsetme == {}
    assert teshis["kok_neden"] == "solver_belirsiz_veya_timeout"


def test_unknown_after_infeasible_stops_before_rule_relaxation():
    gun_tipleri, personeller, gorevler, hedefler = _minimal_veri()
    gorevler[0].exclusive = True
    kurallar = [SolverKural(tur="ayri", kisiler=[1, 2])]

    class SequenceSolver:
        calls = []
        results = [
            SolverSonuc(False, [], {"status": "INFEASIBLE"}, 1, "infeasible"),
            SolverSonuc(False, [], {"status": "UNKNOWN", "timeout_olasi": True}, 1, "unknown"),
        ]

        def __init__(self, **kwargs):
            type(self).calls.append(kwargs)

        def coz(self):
            return type(self).results.pop(0)

    plan = {
        "plan_hash": "old",
        "kaynak": "test",
        "olusturulan_ara_gun": 1,
        "hedefler": hedefler,
        "gun_iskeleti": {"aktif": False},
        "uygulama": {"yetkili": True, "toplam_hard": True},
        "meta": {},
    }
    with patch("solve_strategy.NobetSolver", SequenceSolver):
        sonuc, gevsetme, teshis, _ = solve_with_diagnostics(
            gun_sayisi=2,
            gun_tipleri=gun_tipleri,
            personeller=personeller,
            gorevler=gorevler,
            kurallar=kurallar,
            gorev_havuzlari={},
            kisitlama_istisnalari=[],
            birlikte_istisnalari=[],
            aragun_istisnalari=[],
            manuel_atamalar=[],
            hedefler=hedefler,
            ara_gun=1,
            max_sure=2,
            yil=2026,
            ay=7,
            resmi_tatiller=[],
            data={},
            plan_kontrati=plan,
        )

    assert len(SequenceSolver.calls) == 2
    assert all(call["gorevler"][0].exclusive is True for call in SequenceSolver.calls)
    assert all(any(k.tur == "ayri" for k in call["kurallar"]) for call in SequenceSolver.calls)
    assert sonuc.istatistikler["status"] == "UNKNOWN"
    assert gevsetme.get("plan_gevsetme_denendi") is True
    assert "exclusive_gevsetildi" not in gevsetme
    assert "ayri_gevsetildi" not in gevsetme
    assert teshis["kok_neden"] == "solver_belirsiz_veya_timeout"


def test_plan_relaxation_uses_normal_result_pipeline():
    gun_tipleri, personeller, gorevler, hedefler = _minimal_veri()

    class SequenceSolver:
        results = [
            SolverSonuc(False, [], {"status": "INFEASIBLE"}, 1, "infeasible"),
            SolverSonuc(True, [{"gun": 1}], {"status": "FEASIBLE", "bos_slot_sayisi": 0}, 1, "ok"),
        ]

        def __init__(self, **kwargs):
            pass

        def coz(self):
            return type(self).results.pop(0)

    plan = {
        "plan_hash": "old",
        "kaynak": "test",
        "olusturulan_ara_gun": 1,
        "hedefler": hedefler,
        "gun_iskeleti": {"aktif": False},
        "uygulama": {
            "yetkili": True,
            "toplam_hard": True,
            "gun_tipi_toleransi": 0,
            "gorev_kota_toleransi": 0,
            "gun_iskeleti_toleransi": 0,
        },
        "meta": {},
    }
    with patch("solve_strategy.NobetSolver", SequenceSolver):
        sonuc, gevsetme, _, _ = solve_with_diagnostics(
            gun_sayisi=2,
            gun_tipleri=gun_tipleri,
            personeller=personeller,
            gorevler=gorevler,
            kurallar=[],
            gorev_havuzlari={},
            kisitlama_istisnalari=[],
            birlikte_istisnalari=[],
            aragun_istisnalari=[],
            manuel_atamalar=[],
            hedefler=hedefler,
            ara_gun=1,
            max_sure=2,
            yil=2026,
            ay=7,
            resmi_tatiller=[],
            data={},
            plan_kontrati=plan,
        )
    assert sonuc.basarili is True
    assert gevsetme["plan_gevsetildi"] is True
    assert "doluluk_raporu" in sonuc.istatistikler
    kontrat = sonuc.istatistikler["plan"]["kontrat"]
    assert kontrat["uygulama"]["toplam_hard"] is False
    assert kontrat["plan_hash"] != "old"


def test_zero_budget_starts_no_solver():
    gun_tipleri, personeller, gorevler, hedefler = _minimal_veri()

    class NeverSolver:
        def __init__(self, **kwargs):
            raise AssertionError("Solver must not start after the global deadline")

    with patch("solve_strategy.NobetSolver", NeverSolver):
        sonuc, _, teshis, _ = solve_with_diagnostics(
            gun_sayisi=2,
            gun_tipleri=gun_tipleri,
            personeller=personeller,
            gorevler=gorevler,
            kurallar=[],
            gorev_havuzlari={},
            kisitlama_istisnalari=[],
            birlikte_istisnalari=[],
            aragun_istisnalari=[],
            manuel_atamalar=[],
            hedefler=hedefler,
            ara_gun=1,
            max_sure=0,
            yil=2026,
            ay=7,
            resmi_tatiller=[],
            data={},
        )
    assert sonuc.istatistikler["status"] == "DEADLINE_EXCEEDED"
    assert teshis["kok_neden"] == "global_sure_butcesi_doldu"


def test_kurum_profili_bayragi_akisi():
    """Madde 0: kurumProfili bayragi parse edilir + iki solver modeline akar.

    Geriye tam uyumlu: bayrak verilmezse default 'genel' (mevcut davranis).
    Bu asamada bayrak yalnizca SAKLANIR; hicbir kisit degisikligi yapmaz.
    """
    # 1) Saf normalizer: 112 varyantlari -> "112", digerleri -> "genel".
    assert parse_kurum_profili("112") == "112"
    assert parse_kurum_profili("112 Ambulans") == "112"
    assert parse_kurum_profili("AMBULANS") == "112"
    assert parse_kurum_profili("Genel Hastane") == "genel"
    assert parse_kurum_profili("hastane") == "genel"
    assert parse_kurum_profili(None) == "genel"
    assert parse_kurum_profili("") == "genel"
    assert parse_kurum_profili("bilinmeyen") == "genel"

    gun_tipleri, personeller, gorevler, hedefler = _minimal_veri()

    # 2) Hedef modeli bayragi saklar; default geriye uyumlu "genel".
    h_default = HedefHesaplayici(
        gun_sayisi=2, gun_tipleri=gun_tipleri,
        personeller=personeller, gorevler=gorevler,
    )
    assert h_default.kurum_profili == "genel"
    h_112 = HedefHesaplayici(
        gun_sayisi=2, gun_tipleri=gun_tipleri,
        personeller=personeller, gorevler=gorevler,
        kurum_profili="112",
    )
    assert h_112.kurum_profili == "112"

    # 3) Cizelge modeli bayragi saklar; default "genel".
    s_default = NobetSolver(
        gun_sayisi=2, gun_tipleri=gun_tipleri,
        personeller=personeller, gorevler=gorevler, hedefler=hedefler,
    )
    assert s_default.kurum_profili == "genel"
    s_112 = NobetSolver(
        gun_sayisi=2, gun_tipleri=gun_tipleri,
        personeller=personeller, gorevler=gorevler, hedefler=hedefler,
        kurum_profili="112",
    )
    assert s_112.kurum_profili == "112"

    # 4) ortak_plan_uret bayragi hedef modeline gecirir (imza akis dogrulama).
    from planlayici import ortak_plan_uret
    plan = ortak_plan_uret(
        gun_sayisi=2, gun_tipleri=gun_tipleri,
        personeller=personeller, gorevler=gorevler,
        kurum_profili="112",
    )
    assert isinstance(plan, dict)


def test_izin_turu_ayrimi_veri_modeli():
    """Madde 1: izin turleri (izin/egitim/rapor/nobet_izni/mazeret) ayristirilir.

    Mevcut ``mazeret_gunleri`` (schedule bloklayan birlesim) korunur; paralel
    ``izin_turleri`` haritasi tur bilgisini SAKLAR (madde 2 mesai-borcu dususu
    ve madde 5 izin yerlesimi bunu tuketecek). Bu asamada davranis degismez.
    """
    from utils import _extract_izin_turleri, _extract_mazeret_gunleri

    p = {
        "yillikIzinler": [3, 4],
        "raporlar": [5],
        "egitimler": [6],
        "nobetIzinleri": [7],
        "mazeretler": [8],
    }
    turler = _extract_izin_turleri(p)
    assert turler[3] == "izin"
    assert turler[4] == "izin"
    assert turler[5] == "rapor"
    assert turler[6] == "egitim"
    assert turler[7] == "nobet_izni"
    assert turler[8] == "mazeret"

    # Cakisma: yuksek oncelikli kaynak (izin/rapor/egitim) plain mazeret'i yener.
    assert _extract_izin_turleri({"mazeretler": [3], "yillikIzinler": [3]})[3] == "izin"
    # Bos girdi -> bos harita (geriye tam uyumlu).
    assert _extract_izin_turleri({}) == {}

    # mazeret_gunleri artik egitim/rapor gunlerini de kapsamali (schedule bloklanir).
    mg = _extract_mazeret_gunleri({"raporlar": [5], "egitimler": [6], "yillikIzinler": [3]})
    assert {3, 5, 6} <= mg

    # SolverPersonel izin_turleri tasir; default bos (geriye uyumlu).
    assert SolverPersonel(id=1, ad="X").izin_turleri == {}

    # Parser ucu: izin_turleri SolverPersonel'e akar.
    kisiler = parse_solver_personeller_hedef({
        "personeller": [{"id": 1, "ad": "A", "yillikIzinler": [2], "raporlar": [3]}]
    })
    assert kisiler[0].izin_turleri == {2: "izin", 3: "rapor"}
    assert {2, 3} <= kisiler[0].mazeret_gunleri


def test_mesai_bazli_min_nobet_112_soft():
    """Madde 2: 112 profilinde min nobet mesai saatinden turetilir (SOFT).

    is_gunu = hafta ici (hici/prs/cum), resmi tatil haric. izin/egitim/rapor
    IS GUNUNE denk gelince borctan duser. min = ceil(net_is_gunu / 3).
    Kapasite yetmezse INFEASIBLE OLMAZ: alt sinir kapasiteye kirpilir, acik
    ('min_nobet_acigi') raporlanir. Genel profilde mesai hesabi UYGULANMAZ.
    """
    gorev = [SolverGorev(id=1, ad="X", slot_idx=0, base_name="X")]
    is_gunu9 = {g: "hici" for g in range(1, 10)}          # 9 is gunu
    is_gunu9[10] = "cmt"; is_gunu9[11] = "pzr"            # hafta sonu (sayilmaz)

    # (a) izinsiz: ceil(9/3) = 3.
    h = HedefHesaplayici(gun_sayisi=11, gun_tipleri=is_gunu9,
                         personeller=[SolverPersonel(id=1, ad="A")], gorevler=gorev,
                         ara_gun=0, kurum_profili="112")
    assert h._mesai_min_nobet(SolverPersonel(id=1, ad="A")) == 3

    # (b) izin/rapor IS GUNUNDE borctan duser; hafta sonu izni (gun10) sayilmaz.
    p_izin = SolverPersonel(id=1, ad="A",
                            izin_turleri={1: "izin", 2: "izin", 3: "rapor", 10: "izin"})
    assert h._mesai_min_nobet(p_izin) == 2  # net 6 -> ceil(6/3)=2

    # (c) Cuma WE grubundadir, bu nedenle mesai gunu sayilmaz.
    gt = {g: "hici" for g in range(1, 10)}
    gt[10] = "cum"                                        # tip'e gore is gunu gibi
    h_tatilsiz = HedefHesaplayici(gun_sayisi=10, gun_tipleri=gt,
                                  personeller=[SolverPersonel(id=1, ad="A")], gorevler=gorev,
                                  ara_gun=0, kurum_profili="112")
    assert h_tatilsiz._mesai_min_nobet(SolverPersonel(id=1, ad="A")) == 3  # 9 hici -> ceil(9/3)=3
    h_tatil = HedefHesaplayici(gun_sayisi=10, gun_tipleri=gt,
                               personeller=[SolverPersonel(id=1, ad="A")], gorevler=gorev,
                               ara_gun=0, kurum_profili="112", resmi_tatil_gunleri={10})
    assert h_tatil._mesai_min_nobet(SolverPersonel(id=1, ad="A")) == 3  # Cuma zaten WE, 9 hici -> 3

    # (d) genel profilde mesai hesabi 0 (mevcut min_nobet mekanizmasi gecerli).
    h_gen = HedefHesaplayici(gun_sayisi=11, gun_tipleri=is_gunu9,
                             personeller=[SolverPersonel(id=1, ad="A")], gorevler=gorev,
                             ara_gun=0)
    assert h_gen._mesai_min_nobet(SolverPersonel(id=1, ad="A")) == 0

    # (e) SOFT: kapasite (max_nobet) mesai min'in altinda -> INFEASIBLE DEGIL, acik raporlanir.
    #     Kisi1 max_nobet=1 ama mesai min=3; Kisi2 talebi emer.
    kisiler = [SolverPersonel(id=1, ad="Kisitli", max_nobet=1),
               SolverPersonel(id=2, ad="Serbest")]
    sonuc = HedefHesaplayici(gun_sayisi=11, gun_tipleri=is_gunu9, personeller=kisiler,
                             gorevler=gorev, ara_gun=0, kurum_profili="112").hesapla()
    assert sonuc.basarili is True, sonuc.mesaj
    h1 = next(h for h in sonuc.hedefler if h["id"] == 1)
    assert h1["adalet"]["sinirlar"]["min_nobet_acigi"] == 2   # 3 hedef - 1 kapasite
    assert h1["hedef_toplam"] <= 1

    # (f) Acik ozeti istatistiklerde: kim/ne kadar eksik + neden + oneri.
    aciklar = sonuc.istatistikler.get("min_nobet_aciklari", [])
    kisitli = next(a for a in aciklar if a["personel_id"] == 1)
    assert kisitli["acik"] == 2
    assert kisitli["hedef_min_nobet"] == 3 and kisitli["ulasilabilen"] == 1
    assert kisitli["neden"] == "max_nobet"       # max_nobet=1 baglayici
    assert kisitli["oneri"]                        # somut oneri metni dolu

    # (g) Genel profilde acik ozeti bos (mesai hesabi pasif).
    genel_sonuc = HedefHesaplayici(gun_sayisi=11, gun_tipleri=is_gunu9, personeller=kisiler,
                                   gorevler=gorev, ara_gun=0).hesapla()
    assert genel_sonuc.istatistikler.get("min_nobet_aciklari", []) == []


def test_hedef_cozumsuzlugunde_insan_dili_tani():
    """Hedef modeli çözülemezse kullanıcıya ham CP-SAT debug'ı gösterilmez.

    Eskiden mesaj "Hedef CP-SAT cozumsuz: STATUS=3 | ... IZOLASYON: TEST1..."
    diye frontend'e kadar gidiyordu (index.html throw new Error(result.mesaj)).
    Artık: anlaşılır cümle + yapılandırılmış tanı + somut öneri; ham debug
    yalnız istatistiklerde (konsol/admin) kalır.

    Senaryo: 3 ekip × 31 gün = 93 slot, 8 personel, ara_gun=2 → kişi başı
    tavan ceil(31/3)=11, toplam 88 < 93 → gerçek kapasite yetersizliği.
    """
    gorevler = [SolverGorev(id=i + 1, ad=f"E{i+1}", slot_idx=i, base_name=f"E{i+1}")
                for i in range(3)]
    gun_tipleri = {g: "hici" for g in range(1, 32)}
    kisiler = [SolverPersonel(id=i, ad=f"P{i}") for i in range(1, 9)]

    sonuc = HedefHesaplayici(gun_sayisi=31, gun_tipleri=gun_tipleri,
                             personeller=kisiler, gorevler=gorevler,
                             ara_gun=2).hesapla()
    assert sonuc.basarili is False

    # Ham çözücü içi kullanıcıya sızmamalı.
    for sizinti in ("STATUS=", "IZOLASYON", "CP-SAT", "TEST1", "KISI_DETAY"):
        assert sizinti not in sonuc.mesaj, f"ham debug sizdi: {sonuc.mesaj[:120]}"
    assert "nöbet" in sonuc.mesaj.lower() or "personel" in sonuc.mesaj.lower()

    tani = sonuc.istatistikler.get("hedef_tanisi", {})
    assert sonuc.istatistikler.get("status") == "INFEASIBLE"
    assert sonuc.istatistikler.get("karar_durumu") == "INFEASIBLE"
    assert sonuc.istatistikler.get("optimum_kanitlandi") is False
    assert tani.get("neden") == "kapasite_yetersiz", tani
    assert tani.get("oneriler"), tani
    # Ara gün somut önerisi: 2 → 1 kapasiteyi 93'ün üstüne çıkarır.
    assert any("ara g" in o.lower() for o in tani["oneriler"]), tani["oneriler"]
    # Debug detayı kaybolmadı (admin paneli / konsol için).
    assert "STATUS=" in tani.get("debug", "")


def test_mesai_min_global_tasma_cizelgeyi_kirmaz():
    """112: mesai min nöbet talebi TOPLAM slot arzını aşınca çizelge kırılmaz.

    Madde 2a min nöbeti "soft" ilan etmişti ama kırpma yalnız KİŞİ bazındaydı
    (``min_nobet > ust_sinir``). Alt sınırlar ``t[pid]`` domainine girip
    ``sum(t) == toplam_slot`` hard eşitliğiyle çakışınca model INFEASIBLE
    oluyordu — gerçek 112 kadrolarının çoğunda (personel > slot/min) tetikleniyor.

    Beklenen: liste üretilir, slot toplamı korunur, açık kim/ne kadar diye
    raporlanır. Genel profil etkilenmez.
    """
    def _kisiler():
        return [SolverPersonel(id=i, ad=f"P{i}") for i in range(1, 5)]

    gorev = [SolverGorev(id=1, ad="Ekip", slot_idx=0, base_name="Ekip")]
    gun_tipleri = {g: "hici" for g in range(1, 10)}   # 9 iş günü × 1 slot = 9 slot

    # kişi başı min = ceil(9/3) = 3 → 4 kişi × 3 = 12 talep > 9 arz.
    sonuc = HedefHesaplayici(gun_sayisi=9, gun_tipleri=gun_tipleri,
                             personeller=_kisiler(), gorevler=gorev,
                             ara_gun=0, kurum_profili="112").hesapla()
    assert sonuc.basarili is True, sonuc.mesaj
    assert sum(h["hedef_toplam"] for h in sonuc.hedefler) == 9   # arz korunur

    # Açık raporlanır: 12 talep − 9 arz = 3 nöbetlik toplam açık.
    aciklar = sonuc.istatistikler.get("min_nobet_aciklari", [])
    assert sum(a["acik"] for a in aciklar) == 3, aciklar
    for a in aciklar:
        assert a["hedef_min_nobet"] == 3
        assert a["ulasilabilen"] == a["hedef_min_nobet"] - a["acik"]
        assert a["oneri"]        # kullanıcıya somut aksiyon metni

    # Genel profil bu senaryoda zaten çalışıyordu — regresyon olmamalı.
    genel = HedefHesaplayici(gun_sayisi=9, gun_tipleri=gun_tipleri,
                             personeller=_kisiler(), gorevler=gorev,
                             ara_gun=0).hesapla()
    assert genel.basarili is True, genel.mesaj
    assert genel.istatistikler.get("min_nobet_aciklari", []) == []


def test_max_ara_gun_112_soft():
    """Madde 3: 112 profilinde max ara gün SOFT ceza (kör-hard DEĞİL).

    H4 (min ara gün, hard) ile makas kurmamak + gevşetme döngüsünü şaşırtmamak
    için max ara gün penceresi SOFT cezayla uygulanır: sağlanamazsa INFEASIBLE
    olmaz. Ulaşılabilir senaryoda ceza nöbetleri ≤ max_ara_gun aralıkla yayar.
    Genel profilde tamamen pasif (davranış değişmez).
    """
    gorevler = [SolverGorev(id=0, ad="Acil", slot_idx=0, base_name="Acil")]

    def _coz(gun_sayisi, hedef_toplam, kurum_profili="genel", max_ara_gun=0):
        gun_tipleri = {g: "hici" for g in range(1, gun_sayisi + 1)}
        hedefler = {1: {"hedef_toplam": hedef_toplam,
                        "hedef_tipler": {"hici": hedef_toplam, "prs": 0,
                                         "cum": 0, "cmt": 0, "pzr": 0}}}
        return NobetSolver(
            gun_sayisi=gun_sayisi, gun_tipleri=gun_tipleri,
            personeller=[SolverPersonel(id=1, ad="A", mazeret_gunleri=set())],
            gorevler=gorevler, kurallar=[], gorev_havuzlari={},
            kisitlama_istisnalari=[], birlikte_istisnalari=[], aragun_istisnalari=[],
            manuel_atamalar=[], hedefler=hedefler, ara_gun=0, max_sure_saniye=10,
            kurum_profili=kurum_profili, max_ara_gun=max_ara_gun,
        ).coz()

    def _max_gap(sonuc):
        gunler = sorted(a["gun"] for a in sonuc.atamalar if a["personel_id"] == 1)
        farklar = [gunler[i + 1] - gunler[i] for i in range(len(gunler) - 1)]
        return max(farklar) if farklar else 0

    # (a) Stat bayrağı: genel -> 0, 112 -> 5 (yalnız 112'de aktif).
    s_genel = _coz(15, 3, "genel", 0)
    assert s_genel.istatistikler.get("max_ara_gun", 0) == 0
    s_112 = _coz(15, 3, "112", 5)
    assert s_112.istatistikler.get("max_ara_gun") == 5

    # (b) 112, ulaşılabilir: 3 nöbet/15 gün -> ardışık max aralık <= 5.
    assert s_112.basarili is True, s_112.mesaj
    assert _max_gap(s_112) <= 5

    # (c) SOFT: max-gap sağlanamayan senaryo (2 nöbet/20 gün) INFEASIBLE OLMAZ.
    s_soft = _coz(20, 2, "112", 5)
    assert s_soft.basarili is True, s_soft.mesaj


def test_yari_vardiya_onerileri_112():
    """Madde 4: 12/12 son çare doldurma (yalnız 112 profili, kullanıcı onaylı).

    Boş slot normal/takasla dolamayınca, yapısal uygun kişiler gündüz+gece
    12'şer saatle böler. Gece adayı g-1'de nöbette OLMAMALI (sabah çıkan o
    akşam yazılamaz) ve g+1'de olmamalı. Salt-okunur; Madde 2 (24s) değişmez.
    """
    personeller = [
        SolverPersonel(id=1, ad="A"),
        SolverPersonel(id=2, ad="B"),
        SolverPersonel(id=3, ad="C"),
    ]
    # A@gün1, B@gün5 (kotaları dolu ama gündüz/gece uygun); C@gün2 = (3. günün
    # g-1'i) → C gece adayı OLAMAZ (dinlenme). 3. gün boş → 12/12 önerisi.
    atamalar = [
        {"gun": 1, "slot_idx": 0, "personel_id": 1},
        {"gun": 5, "slot_idx": 0, "personel_id": 2},
        {"gun": 2, "slot_idx": 0, "personel_id": 3},
    ]
    solver = _takas_solver(personeller, ara_gun=0, gun_sayisi=5, kurum_profili="112")
    oneriler = solver._bos_slot_takas_onerileri(atamalar)
    yari = [o for o in oneriler if o["gun"] == 3 and o["tur"] == "yari_vardiya"]
    assert len(yari) >= 1, oneriler
    o = yari[0]
    assert o["gece_personel_id"] != 3          # C (g-1'de nöbette) gece olamaz
    assert o["gunduz_personel_id"] != o["gece_personel_id"]  # iki farklı kişi
    assert {o["gunduz_personel_id"], o["gece_personel_id"]} <= {1, 2}

    # Genel profilde 12/12 önerisi YOK (yalnız 112'ye özel).
    genel = _takas_solver(personeller, ara_gun=0, gun_sayisi=5, kurum_profili="genel")
    oneriler_g = genel._bos_slot_takas_onerileri(atamalar)
    assert not [o for o in oneriler_g if o["tur"] == "yari_vardiya"], oneriler_g


def test_solver_yollari_genel_min_nobet_hard_semantigini_paylasir():
    """Normal, hazırlık ve teşhis yolları aynı genel min_nobet kuralını görür.

    Tek slotu iki kişinin ayrı ayrı asgari bir nöbet talebiyle doldurmak
    imkânsızdır. Genel profilde bütün çözüm yolları bunu reddetmeli; 112
    profilinde aynı alan mesai borcu/soft hedef olduğu için çizelgeyi
    kırmamalıdır.
    """
    gun_tipleri = {1: "hici"}
    personeller = [
        SolverPersonel(id=1, ad="A", min_nobet=1),
        SolverPersonel(id=2, ad="B", min_nobet=1),
    ]
    gorevler = [SolverGorev(id=1, ad="R", slot_idx=0, base_name="R")]
    hedefler = {
        1: {"hedef_toplam": 1, "hedef_tipler": {}},
        2: {"hedef_toplam": 1, "hedef_tipler": {}},
    }

    def solver_olustur(profil):
        return NobetSolver(
            gun_sayisi=1,
            gun_tipleri=gun_tipleri,
            personeller=personeller,
            gorevler=gorevler,
            hedefler=hedefler,
            ara_gun=0,
            max_sure_saniye=2,
            kurum_profili=profil,
        )

    genel_normal = solver_olustur("genel").coz()
    genel_tam = solver_olustur("genel").tam_doluluk_fizibilitesi(2)
    genel_minimum = solver_olustur("genel").minimum_bosluk_coz(2)
    genel_core = solver_olustur("genel").diagnose_with_unsat_core(2)

    for sonuc in (genel_normal, genel_tam, genel_minimum):
        assert sonuc.basarili is False, sonuc
        assert sonuc.istatistikler["status"] == "INFEASIBLE", sonuc.istatistikler
    assert genel_core["status"] == "INFEASIBLE", genel_core
    assert any(
        str(kayit.get("group", "")).startswith("GENEL_MIN_NOBET:")
        for kayit in genel_core.get("core_groups", [])
    ), genel_core

    # 112'de min_nobet hard yapılmaz: tek slot tam doldurulabilir ve iki
    # kişiden birinin soft asgari hedefi karşılanmayabilir.
    for sonuc in (
        solver_olustur("112").coz(),
        solver_olustur("112").tam_doluluk_fizibilitesi(2),
        solver_olustur("112").minimum_bosluk_coz(2),
    ):
        assert sonuc.basarili is True, sonuc.mesaj
        assert len(sonuc.atamalar) == 1, sonuc.atamalar
        assert sonuc.istatistikler["bos_slot_sayisi"] == 0, sonuc.istatistikler


def test_izin_yerlesim_112():
    """Madde 5: 112, yıllık izin öncesi 2 gün boşluk + sonrası ilk iş günü (SOFT).

    Yalnız yıllık izin (tur=='izin'); rapor/eğitim hariç. Öncesi: izin başından
    2 gün önce nöbet yazılmaması tercih edilir. Sonrası: izin bitiminden sonraki
    ilk iş gününe (hici/prs/cum) nöbet tercih edilir (hafta sonu araya girse de).
    """
    gun_tipleri = {1: "hici", 2: "hici", 3: "hici", 4: "hici", 5: "hici",
                   6: "hici", 7: "hici", 8: "cmt", 9: "pzr", 10: "hici", 11: "hici"}
    p = SolverPersonel(id=1, ad="A",
                       izin_turleri={2: "rapor", 5: "izin", 6: "izin", 7: "izin"},
                       mazeret_gunleri={2, 5, 6, 7})
    solver = NobetSolver(
        gun_sayisi=11, gun_tipleri=gun_tipleri, personeller=[p],
        gorevler=[SolverGorev(id=1, ad="R", slot_idx=0, base_name="R")],
        kurallar=[], gorev_havuzlari={}, kisitlama_istisnalari=[],
        birlikte_istisnalari=[], aragun_istisnalari=[], manuel_atamalar=[],
        hedefler={1: {"hedef_toplam": 1, "hedef_tipler": {"hici": 1}}},
        ara_gun=0, max_sure_saniye=5, kurum_profili="112",
    )
    # Yalnız yıllık izin blokları (rapor gün2 hariç), ardışık gruplanır.
    assert solver._yillik_izin_bloklari(p) == [[5, 6, 7]]
    # izin bitişi gün7; 8=cmt,9=pzr hafta sonu -> ilk iş günü gün10.
    assert solver._ilk_is_gunu_sonrasi(7) == 10
    assert solver._ilk_is_gunu_sonrasi(3) == 4       # ertesi gün iş günüyse onu döner
    assert solver._ilk_is_gunu_sonrasi(11) is None   # sonrası iş günü yoksa None

    # Davranışsal (SOFT): tek nöbet izin sonrası ilk iş gününe (gün10) yerleşir.
    sonuc = solver.coz()
    assert sonuc.basarili is True, sonuc.mesaj
    gunler = sorted(a["gun"] for a in sonuc.atamalar if a["personel_id"] == 1)
    assert gunler == [10], gunler



def test_fizibilite_detaylari_insan_diline_cevrilir():
    """Her INFEASIBLE dali ham ID yerine personel adi + aciklama cumlesi dondurur."""
    def P(pid, ad, **kw):
        return SolverPersonel(id=pid, ad=ad, **kw)

    # 1) PERSONEL_YETERSIZ
    s = gun_bazli_fizibilite_kontrolu(
        gun_sayisi=1, personeller=[P(1, "Ayhan")], slot_sayisi=3,
    )
    assert s["neden"]["kod"] == "PERSONEL_YETERSIZ", s
    assert "aciklama" in s["neden"]["detay"], s
    assert "3" in s["neden"]["detay"]["aciklama"]

    # 2) MANUEL_KISI_GUN_CAKISMASI
    s = gun_bazli_fizibilite_kontrolu(
        gun_sayisi=2, personeller=[P(1, "Ayhan"), P(2, "Veli")], slot_sayisi=1,
        manuel_atamalar=[
            SolverAtama(personel_id=1, gun=1, slot_idx=0),
            SolverAtama(personel_id=1, gun=1, slot_idx=1),
        ],
    )
    assert s["neden"]["kod"] == "MANUEL_KISI_GUN_CAKISMASI", s
    d = s["neden"]["detay"]
    assert d["personel_ad"] == "Ayhan", d
    assert "Ayhan" in d["aciklama"], d

    # 3) MANUEL_SLOT_CAKISMASI
    s = gun_bazli_fizibilite_kontrolu(
        gun_sayisi=2, personeller=[P(1, "Ayhan"), P(2, "Veli")], slot_sayisi=1,
        manuel_atamalar=[
            SolverAtama(personel_id=1, gun=1, slot_idx=0),
            SolverAtama(personel_id=2, gun=1, slot_idx=0),
        ],
    )
    assert s["neden"]["kod"] == "MANUEL_SLOT_CAKISMASI", s
    d = s["neden"]["detay"]
    assert d["personel_adlari"] == ["Ayhan", "Veli"], d
    assert "Ayhan" in d["aciklama"] and "Veli" in d["aciklama"], d

    # 4) MANUEL_MAZERET_CAKISMASI
    s = gun_bazli_fizibilite_kontrolu(
        gun_sayisi=2, personeller=[P(1, "Ayhan", mazeret_gunleri={1}), P(2, "Veli")],
        slot_sayisi=1, manuel_atamalar=[SolverAtama(personel_id=1, gun=1, slot_idx=0)],
    )
    assert s["neden"]["kod"] == "MANUEL_MAZERET_CAKISMASI", s
    d = s["neden"]["detay"]
    assert d["personel_ad"] == "Ayhan", d
    assert "Ayhan" in d["aciklama"], d

    # 5) MANUEL_ARA_GUN_CAKISMASI
    s = gun_bazli_fizibilite_kontrolu(
        gun_sayisi=4, personeller=[P(1, "Ayhan"), P(2, "Veli")], slot_sayisi=1, ara_gun=2,
        manuel_atamalar=[
            SolverAtama(personel_id=1, gun=1, slot_idx=0),
            SolverAtama(personel_id=1, gun=2, slot_idx=0),
        ],
    )
    assert s["neden"]["kod"] == "MANUEL_ARA_GUN_CAKISMASI", s
    d = s["neden"]["detay"]
    assert d["personel_ad"] == "Ayhan", d
    assert "Ayhan" in d["aciklama"], d

    # 6) GUNLUK_MAZERET_KAPASITESI
    s = gun_bazli_fizibilite_kontrolu(
        gun_sayisi=1,
        personeller=[
            P(1, "Ayhan", mazeret_gunleri={1}),
            P(2, "Veli", mazeret_gunleri={1}),
            P(3, "Can"),
        ],
        slot_sayisi=2,
    )
    assert s["neden"]["kod"] == "GUNLUK_MAZERET_KAPASITESI", s
    d = s["neden"]["detay"]
    assert "Ayhan" in d["mazeretli_adlar"] and "Veli" in d["mazeretli_adlar"], d
    assert "Ayhan" in d["aciklama"], d

    # 7) BIRLIKTE_GRUP_SLOT_CAKISMASI
    s = gun_bazli_fizibilite_kontrolu(
        gun_sayisi=1,
        personeller=[P(1, "Ayhan"), P(2, "Veli"), P(3, "Can")],
        slot_sayisi=1, ara_gun=0,
        manuel_atamalar=[SolverAtama(personel_id=1, gun=1, slot_idx=0)],
        birlikte_kurallar=[SolverKural(tur="birlikte", kisiler=[1, 2], politika="hard")],
    )
    assert s["neden"]["kod"] == "BIRLIKTE_GRUP_SLOT_CAKISMASI", s
    d = s["neden"]["detay"]
    assert d["grup_adlari"] == ["Ayhan", "Veli"], d
    assert "Ayhan" in d["aciklama"], d

    # 8) AYRI_KURALI_CAKISMASI — hard ayrı çakışması artık gün-bazlı ön analizde
    # kendi koduyla yakalanır (eski davranış generic'e düşüyordu).
    s = gun_bazli_fizibilite_kontrolu(
        gun_sayisi=2,
        personeller=[P(1, "Ayhan"), P(2, "Veli")],
        slot_sayisi=2, ara_gun=0,
        ayri_kurallar=[SolverKural(tur="ayri", kisiler=[1, 2], politika="kullanici_onayli")],
    )
    assert s["neden"]["kod"] == "AYRI_KURALI_CAKISMASI", s
    assert s["durum"] == "INFEASIBLE", s
    # Soft ayrı fizibiliteyi bozmaz.
    s2 = gun_bazli_fizibilite_kontrolu(
        gun_sayisi=2,
        personeller=[P(1, "Ayhan"), P(2, "Veli")],
        slot_sayisi=2, ara_gun=0,
        ayri_kurallar=[SolverKural(tur="ayri", kisiler=[1, 2], politika="soft")],
    )
    assert s2["durum"] == "FEASIBLE", s2


def _birlikte_iskelet_ornegi():
    # İskelet iki çifti ayırıyor. Tam dolulukta [1,2] bir araya gelebilir.
    return NobetSolver(
        gun_sayisi=2, gun_tipleri={1: 'hici', 2: 'hici'}, ara_gun=2,
        personeller=[SolverPersonel(i, str(i)) for i in range(1, 5)],
        gorevler=[SolverGorev(i, f'Acil #{i+1}', i, 'Acil') for i in range(2)],
        kurallar=[SolverKural('birlikte', [1, 2], 'soft')],
        hedefler={i: {'hedef_toplam': 1, 'hedef_tipler': {'hici': 1}} for i in range(1, 5)},
        plan_kontrati={
            'uygulama': {'yetkili': True, 'toplam_hard': True, 'gun_tipi_toleransi': 0,
                         'gun_iskeleti_kullan': True, 'gun_iskeleti_hard': False},
            'gun_iskeleti': {'aktif': True, 'uygulanabilir_personeller': [1, 2, 3, 4],
                             'personel_gunleri': {'1': [1], '2': [2], '3': [1], '4': [2]}},
        },
        max_sure_saniye=3,
    )


def test_together_pass_beats_conflicting_soft_skeleton_and_preserves_coverage():
    # Eski ağırlıklı amaç iki iskelet değişimi (8000) yerine tek grup
    # kaybını (6100) tercih ediyordu.
    r = _birlikte_iskelet_ornegi().coz()
    s = r.istatistikler
    assert r.basarili and s['status'] == 'OPTIMAL', s
    assert s['bos_slot_sayisi'] == 0
    assert s['birlikte_solver_status'] == 'OPTIMAL'
    assert s['birlikte_bulunan'] == s['birlikte_ust_sinir'] == 1
    assert s['birlikte_gruplar'][0]['uyumlu_gun_sayisi'] == 1


def test_together_pass_handles_full_triples_and_never_credits_partial_pairs():
    solver = NobetSolver(
        gun_sayisi=2, gun_tipleri={1: 'hici', 2: 'hici'}, ara_gun=2,
        personeller=[SolverPersonel(i, str(i)) for i in range(1, 7)],
        gorevler=[SolverGorev(i, ad, i, ad) for i, ad in enumerate(('Ameliyathane', 'KVC', 'Mavi Kod'))],
        kurallar=[SolverKural('birlikte', [1, 2, 3], 'soft')],
        hedefler={i: {'hedef_toplam': 1, 'hedef_tipler': {'hici': 1}} for i in range(1, 7)},
        max_sure_saniye=3,
    )
    r = solver.coz()
    assert r.basarili and r.istatistikler['birlikte_bulunan'] == 1
    # Ayrı tutulan çiftten biri Mavi Kod'da iken üçü de aynı gün çalışabilir.
    solver.kurallar.append(SolverKural('ayri', [1, 3], 'hard'))
    r = solver.coz()
    assert r.basarili and r.istatistikler['birlikte_bulunan'] == 1
    g = r.istatistikler['birlikte_gruplar'][0]
    assert g['ust_sinir'] == 1
    assert any(a['personel_id'] in (1, 3) and a['gorev'] == 'Mavi Kod'
               for a in g['gun_detaylari'][0]['atamalar'])
    # İkisi de ameliyathane/KVC ekibiyle sınırlıysa üçlü artık birleşemez.
    solver.gorev_havuzlari['Mavi Kod'] = {2, 4, 5, 6}
    r = solver.coz()
    assert r.basarili and r.istatistikler['bos_slot_sayisi'] == 0
    assert r.istatistikler['birlikte_bulunan'] == 0
    g = r.istatistikler['birlikte_gruplar'][0]
    assert g['hedef_gun_sayisi'] == 1 and g['ortak_musait_gun_sayisi'] == 2
    assert g['ust_sinir'] == g['uyumlu_gun_sayisi'] == 0 and g['sinir_nedeni']


def test_together_pass_type_limits_explain_shortfall_without_lowering_goal():
    solver = _birlikte_iskelet_ornegi()
    solver.gun_tipleri[2] = 'prs'
    solver.gunler_by_tip.update({'hici': [1], 'prs': [2]})
    for pid in (2, 4):
        solver.hedefler[pid]['hedef_tipler'] = {'prs': 1}
    r = solver.coz()
    assert r.basarili and r.istatistikler['bos_slot_sayisi'] == 0
    g = r.istatistikler['birlikte_gruplar'][0]
    assert g['hedef_gun_sayisi'] == 1 and g['aile_uygun_gun_sayisi'] == 2
    assert g['ust_sinir'] == g['uyumlu_gun_sayisi'] == 0
    assert 'gün tipi' in g['sinir_nedeni']


def test_together_pass_exhausted_budget_stops_after_first_pass():
    solver = _birlikte_iskelet_ornegi()
    solver.max_sure = 0
    r = solver.coz()
    assert not r.basarili and r.istatistikler['minimum_bosluk_status'] == 'UNKNOWN'
    assert r.istatistikler['birlikte_solver_status'] == r.istatistikler['kalite_solver_status'] == 'SKIPPED'


def test_together_pass_never_reports_optimal_after_timeout():
    from ortools.sat.python import cp_model as cp
    real_solve = cp.CpSolver.Solve
    for stop_at, key in ((2, 'birlikte_solver_status'), (3, 'kalite_solver_status')):
        calls = []

        def timed_solve(self, model):
            calls.append(self.parameters.max_time_in_seconds)
            if len(calls) == stop_at:
                self.parameters.max_time_in_seconds = 0.0
            return real_solve(self, model)

        with patch.object(cp.CpSolver, 'Solve', timed_solve):
            r = _birlikte_iskelet_ornegi().coz()
        assert r.basarili and r.istatistikler['bos_slot_sayisi'] == 0
        assert r.istatistikler[key] == 'UNKNOWN' and r.istatistikler['status'] == 'FEASIBLE'
        if stop_at == 3:
            assert r.istatistikler['birlikte_bulunan'] == 1
            assert r.istatistikler['cozum_asamasi'] == 'birlikte'
        assert len(calls) == 3 and calls[1] <= calls[0] / 2 and calls[2] <= calls[0]


if __name__ == "__main__":
    tests = [name for name in globals() if name.startswith("test_")]
    for name in sorted(tests):
        globals()[name]()
        print(f"PASS {name}")
    print(f"\n*** {len(tests)} REGRESSION TEST PASSED ***")
