"""Verify a nobet_coz UI request and response without running the scheduler.

Read {"request": ..., "result": ...} from stdin or a local UTF-8 file. Only
aggregate measurements and numbered group results are emitted. Keep input
files outside the repository. Exit 0 for a full schedule without hard-rule
violations, 1 for an incomplete or invalid schedule, 2 for invalid input.
"""

import argparse
import calendar
import json
import re
import sys
import unicodedata
from collections import Counter
from datetime import date
from itertools import combinations
from pathlib import Path
from statistics import mean, pstdev

# The signed plan uses internal numeric keys even for fractional UI IDs.
if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from functions.utils import normalize_id


HOURS = {"hici": 8, "prs": 8, "cum": 16, "cmt": 24, "pzr": 16}
WEEKEND = ("cum", "cmt", "pzr")
LEAVES = ("mazeretler", "nobetIzinleri", "yillikIzinler", "egitimler", "raporlar")


def _role(name):
    return re.sub(r"\s+#\d+$", "", str(name or "").strip())


def _enabled(value):
    return str(value).strip().lower() in {"true", "1", "evet"}


def _index(value):
    # Never silently truncate a malformed physical day or slot.
    if isinstance(value, bool) or isinstance(value, float) and not value.is_integer():
        raise ValueError
    return int(value)


def _canonical(value):
    text = unicodedata.normalize("NFKD", _role(value).upper())
    return " ".join(text.encode("ascii", "ignore").decode().split())


def _family(job):
    base = _canonical(job.get("baseName") or job["ad"])
    family = _canonical(job.get("gorevAilesi") or job.get("gorev_ailesi"))
    if family and family != base:
        return family
    if base in {"KVC", "MAVI KOD", "AMELIYATHANE"}:
        return "AMELIYATHANE_MAVI_KOD_KVC"
    return base


def _calendar(req):
    year, month = int(req["yil"]), int(req["ay"])
    days = range(1, calendar.monthrange(year, month)[1] + 1)
    if req.get("gunTipleri") is not None:
        types = {int(g): t for g, t in req["gunTipleri"].items()}
        if set(types) != set(days) or set(types.values()) - HOURS.keys():
            raise ValueError
        return {day: types[day] for day in days}
    holidays = {}
    for holiday in req.get("resmiTatiller", []):
        if holiday["tip"] in ("prs", *WEEKEND):
            holidays.setdefault(int(holiday["gun"]), holiday["tip"])
    week = ("hici", "hici", "hici", "prs", *WEEKEND)
    return {d: holidays.get(d, week[date(year, month, d).weekday()]) for d in days}


def _spread(values):
    values = list(values)
    if not values:
        return None
    avg = mean(values)
    return {"toplam": round(sum(values), 2), "min": round(min(values), 2),
            "max": round(max(values), 2), "ortalama": round(avg, 3),
            "sapma_yuzde": round(100 * pstdev(values) / avg, 2) if avg else 0}


def _hours(raw):
    hours = HOURS.copy()
    if isinstance(raw, dict):
        for day_type, value in raw.items():
            if day_type not in hours or isinstance(value, bool):
                continue
            try:
                number = float(value)
            except (TypeError, ValueError, OverflowError):
                continue
            if number.is_integer() and 0 <= number < 2**53:
                hours[day_type] = int(number)
    return hours


def _metrics(counts, hours):
    """Friday belongs to the weekend in this application's workload policy."""
    weekend = sum(counts[t] for t in WEEKEND)
    weekend_hours = sum(counts[t] * hours[t] for t in WEEKEND)
    total_hours = sum(counts[t] * hours[t] for t in hours)
    return {"nobet": sum(counts.values()), "saat": total_hours,
            "hafta_sonu": weekend, "hafta_sonu_saat": weekend_hours,
            "hafta_ici": sum(counts.values()) - weekend,
            "hafta_ici_saat": total_hours - weekend_hours}


def _summary(req, types, assignments, hours):
    current = []
    history = []
    for person in req["personeller"]:
        pid = normalize_id(person["id"])
        counts = Counter(types[d] for d in assignments[pid])
        current.append({**counts, **_metrics(counts, hours)})
        months = (person.get("gecmisDonem") or {}).get("aylar")
        status = person.get("gecmisVeriDurumu")
        raw = person.get("yillikGerceklesen") or {}
        weight = float(person.get("isYukuKatsayisi", 1))
        if (status not in ("tam", "kismi") or not raw or person.get("esitlemedenMuaf")
                or weight <= 0 or (not months and (months is not None or status == "kismi"))):
            continue
        n = (len({int(m) for m in months if 0 < int(m) < int(req["ay"])})
             if months else int(req["ay"]) - 1)
        if n > 0:
            previous = Counter({t: int(raw.get(t, 0)) for t in HOURS})
            before = _metrics(previous, hours)
            after = _metrics(previous + counts, hours)
            history.append((before, after, n, weight))

    # Compare like exposure: per recorded month and per workload unit.
    historical = {}
    for key in ("nobet", "saat", "hafta_sonu", "hafta_sonu_saat"):
        historical[key] = {
            "once": _spread(a[key] / (n * w) for a, _, n, w in history),
            "sonra": _spread(b[key] / ((n + 1) * w) for _, b, n, w in history),
        }
    return {
        "aylik": {k: _spread(m[k] for m in current) for k in _metrics(Counter(), hours)},
        "gun_tipleri": {t: _spread(m.get(t, 0) for m in current) for t in hours},
        "nobet_dagilimi": dict(sorted(Counter(m["nobet"] for m in current).items())),
        "gecmis": {"kisi": len(history), "ay_ve_katsayi_basina": historical},
    }


def _capacity(days, types, caps, gap, conflict):
    """Max shared dates after rest and type limits, ignoring other groups.

    States retain recent dates to check *all* pairs in a rest window, including
    overlapping approved exceptions. If state growth is excessive the sum of
    type caps remains a valid (loose) upper bound.
    """
    states = {((), (0,) * len(HOURS))}
    for day in days:
        i = tuple(HOURS).index(types[day])
        next_states = set()
        for recent, counts in states:
            recent = tuple(d for d in recent if day - d <= gap)
            next_states.add((recent, counts))
            if counts[i] < caps[types[day]] and not any(conflict(d, day) for d in recent):
                new = counts[:i] + (counts[i] + 1,) + counts[i + 1:]
                next_states.add((recent + (day,), new))
        states = next_states
        if len(states) > 50000:
            return min(len(days), sum(caps.values()))
    return max(sum(counts) for _, counts in states)


def _locked_cells(req):
    locks = req.get("kilitler") or req.get("kilitliHucreler") or []
    if not locks:
        return
    for a in req.get("oncekiAtamalar") or req.get("oncekiCizelge") or []:
        day = int(a["gun"])
        slot = int(a.get("slot_idx", a.get("slotIdx")))
        pid = normalize_id(a.get("personel_id", a.get("personelId")))
        for lock in locks:
            kind = lock.get("tur", lock.get("type"))
            index = lock.get("slot_idx", lock.get("slotIdx"))
            if kind == "hucre":
                fixed = day == int(lock["gun"]) and slot == int(index)
            elif kind == "hafta":
                lo = lock.get("gun_baslangic", lock.get("gunBaslangic", lock.get("baslangic")))
                hi = lock.get("gun_bitis", lock.get("gunBitis", lock.get("bitis")))
                fixed = int(lo) <= day <= int(hi)
            elif kind == "gorev":
                fixed = slot == int(index) if index is not None else (
                    lock["gorev"] in (a.get("gorev_ad"), a.get("gorev_base")))
            elif kind == "personel":
                fixed = pid == normalize_id(lock.get("personel_id", lock.get("personelId")))
            else:
                raise ValueError
            if fixed:
                yield pid, day, slot
                break


def _manual_slot(a, jobs, roles):
    """Use a stable job ID first. Legacy indices may be stale after a reorder."""
    if a.get("gorevId") is not None:
        for i, job in enumerate(jobs):
            if normalize_id(job.get("id")) == normalize_id(a["gorevId"]):
                return i
    base = _role(a.get("gorevBaseAdi"))
    for key in ("slotIdx", "gorevIdx"):
        if a.get(key) is None:
            continue
        i = _index(a[key])
        if 0 <= i < len(jobs) and (not base or roles[i] == base):
            return i
    exact = [i for i, job in enumerate(jobs) if job["ad"] == a.get("gorevAdi")]
    matches = [i for i, role in enumerate(roles) if base and role == base]
    if len(exact) == 1:
        return exact[0]
    if len(matches) == 1:
        return matches[0]
    # Ambiguous manual instructions must never be treated as satisfied.
    return -1


def verify_schedule(request, result):
    req = request
    people = {normalize_id(p["id"]): p for p in req["personeller"]}
    if not people or None in people or len(people) != len(req["personeller"]):
        raise ValueError
    jobs = req["gorevler"]
    if not jobs:
        raise ValueError
    roles = [_role(g.get("baseName") or g["ad"]) for g in jobs]
    families = [_family(g) for g in jobs]
    buildings = [g.get("binaId") or (f"AYRI_BINA:{r}" if g.get("ayriBina") else "ANA_BINA")
                 for g, r in zip(jobs, roles)]
    canonical_roles = [_canonical(role) for role in roles]

    def separation_conflict(left, right):
        if buildings[left] != buildings[right]:
            return False
        pair = {canonical_roles[left], canonical_roles[right]}
        return pair not in ({"MAVI KOD", "AMELIYATHANE"}, {"MAVI KOD", "KVC"})

    slots = range(len(jobs))
    types = _calendar(req)
    gap = int(req.get("araGun", 2))
    hours = _hours(req.get("saatDegerleri"))
    violations = Counter(dict.fromkeys((
        "hatali_atama", "tekrar_slot", "cift_gorev", "mazeret", "ara_gun", "yetki",
        "manuel", "ayri", "zorunlu_birlikte", "kilitli_hedef", "kota", "min_max",
        "plan", "cizelge", "kural_uyesi", "kvc_gunluk_sinir",
    ), 0))
    if len(jobs) != int(req.get("slotSayisi", len(jobs))):
        violations["hatali_atama"] += 1
    stats = result.get("istatistikler") or {}
    plan = req.get("planKontrati") or result.get("planKontrati") or {}
    policy = plan.get("uygulama", {})
    repair = req.get("tamirPolitikasi") or {}
    strict = _enabled(req.get("adilDagitim")) and (
        str(repair.get("mod", "")).strip().lower() == "strict"
        or not _enabled(repair.get("otomatikGevsetme")))
    enforce_plan = strict or bool(plan and policy.get("yetkili", True))
    tol_type = 0 if strict else int(policy.get("gun_tipi_toleransi", 1))
    tol_role = 0 if strict else int(policy.get("gorev_kota_toleransi", 1))
    targets = {normalize_id(k): v for k, v in plan.get("hedefler", {}).items()}
    locks = {normalize_id(k): v for k, v in req.get("kilitliHedefler", {}).items()}
    quotas = {normalize_id(k): v for k, v in req.get("gorevKotaOverrides", {}).items()}
    restrictions = {normalize_id(k["personelId"]): k for k in req.get("gorevKisitlamalari", [])}
    violations["kural_uyesi"] += len((locks.keys() | quotas.keys() | restrictions.keys()) - people.keys())
    if targets and targets.keys() != people.keys():
        violations["plan"] += 1
    skeleton = plan.get("gun_iskeleti") or {}
    fixed_days = {}
    if (enforce_plan and policy.get("gun_iskeleti_kullan", True) and skeleton.get("aktif")
            and policy.get("gun_iskeleti_hard")):
        applies = {normalize_id(pid) for pid in skeleton.get("uygulanabilir_personeller", [])}
        fixed_days = {normalize_id(pid): set(map(int, fixed))
                      for pid, fixed in skeleton.get("personel_gunleri", {}).items()
                      if normalize_id(pid) in applies}

    closed = {_role(k["gorevAdi"]) for k in restrictions.values() if k.get("exclusive")}
    privileged = {r for r, g in zip(roles, jobs) if g.get("exclusive") or g.get("kritik")}
    pools = {_role(r): set(map(normalize_id, ids)) for r, ids in req.get("gorevHavuzlari", {}).items()}
    backup_limits = {_role(r): v for r, v in req.get("gorevHavuzSinirlari", {}).items()}
    if "gorevHavuzlari" not in req:
        for k in restrictions.values():
            if k.get("havuzIds"):
                pools.setdefault(_role(k["gorevAdi"]), set()).update(map(normalize_id, k["havuzIds"]))
    if "gorevHavuzlari" not in req or str(req.get("gorevHavuzlariModu")).strip().upper() == "YEDEK":
        for pid, k in restrictions.items():
            r = _role(k["gorevAdi"])
            if r in pools:
                pools[r].add(pid)

    blocked = {pid: {int(d) for key in LEAVES for d in p.get(key) or []} for pid, p in people.items()}
    exemptions = {(normalize_id(a["personelId"]), int(a["gun"]), _role(a.get("istisnaGorev") or a.get("gorevAdi")))
                  for a in req.get("kisitlamaIstisnalari", [])}
    rest = {(normalize_id(a["personelId"]), *sorted((int(a["gun1"]), int(a["gun2"]))))
            for a in req.get("araGunIstisnalari", [])}
    exceptions = {(normalize_id(a["personelId"]), int(a["gun"])) for a in req.get("birlikteIstisnalari", [])}
    manual = set(_locked_cells(req))
    approved = set()
    for a in req.get("manuelAtamalar", []):
        slot = _manual_slot(a, jobs, roles)
        pid = normalize_id(a.get("personelId"))
        if pid not in people:
            name = a.get("personel") or a.get("personelAd")
            matches = [p for p, data in people.items() if name and data["ad"] == name]
            pid = matches[0] if len(matches) == 1 else None
        if pid not in people or slot not in slots or _index(a["gun"]) not in types:
            violations["manuel"] += 1
            continue
        assignment = (pid, _index(a["gun"]), slot)
        manual.add(assignment)
        if a.get("mazeretOnayli") is True:
            approved.add(assignment)

    def authorized(pid, d, slot):
        role = roles[slot]
        allowed = {_role(r) for r in people[pid].get("yetkiliGorevler", [])}
        if (allowed and role not in allowed) or (role in pools and pid not in pools[role]):
            return False
        k = restrictions.get(pid, {})
        main = _role(k.get("gorevAdi"))
        if role in (main, _role(k.get("tasmaGorevi")), _role(k.get("ikinciTasmaGorevi"))):
            return True
        if main and (pid, d, role) not in exemptions:
            return False
        return role not in closed and (role not in privileged or role in allowed or role in pools)

    def conflict(pid, a, b):
        return 0 < abs(a - b) <= gap and (pid, min(a, b), max(a, b)) not in rest

    grid = {}
    days = {pid: {} for pid in people}
    for a in result["atamalar"]:
        pid, day, slot = normalize_id(a["personel_id"]), _index(a["gun"]), _index(a["slot_idx"])
        if pid not in people or day not in types or slot not in slots:
            violations["hatali_atama"] += 1
            continue
        if (a.get("gun_tipi", types[day]) != types[day]
                or _role(a.get("gorev_base", roles[slot])) != roles[slot]
                or a.get("gorev_ad", jobs[slot]["ad"]) != jobs[slot]["ad"]
                or a.get("personel_ad", people[pid]["ad"]) != people[pid]["ad"]):
            violations["hatali_atama"] += 1
        violations["tekrar_slot"] += (day, slot) in grid
        violations["cift_gorev"] += day in days[pid]
        violations["mazeret"] += day in blocked[pid] and (pid, day, slot) not in approved
        violations["yetki"] += not authorized(pid, day, slot)
        grid[day, slot] = pid
        days[pid][day] = slot
    violations["manuel"] += sum(grid.get((d, s)) != p for p, d, s in manual)
    # Count distinct people with KVC as their main role across all columns.
    kvc = {pid for pid, k in restrictions.items() if _role(k.get("gorevAdi")).upper() == "KVC"}
    kvc_counts = Counter(day for pid in kvc if pid in people for day in days[pid])
    violations["kvc_gunluk_sinir"] = sum(count > 2 for count in kvc_counts.values())
    if "cizelge" in result:
        violations["cizelge"] += len(result["cizelge"]) != len(types)
        for d in types:
            row = result["cizelge"].get(str(d), result["cizelge"].get(d))
            expected = [people[grid[d, s]]["ad"] if (d, s) in grid else None for s in slots]
            violations["cizelge"] += row != expected

    target_counts, type_caps = {}, {}
    deviations = Counter(toplam=0, gun_tipi=0, gorev=0)
    for pid, p in people.items():
        violations["ara_gun"] += sum(conflict(pid, a, b) for a, b in combinations(days[pid], 2))
        n = len(days[pid])
        if req.get("kurumProfili") != "112":
            violations["min_max"] += n < int(p.get("minNobet") or 0)
        if p.get("maxNobet") is not None:
            violations["min_max"] += n > int(p["maxNobet"])
        by_type = Counter(types[d] for d in days[pid])
        by_role = Counter(roles[s] for s in days[pid].values())
        target = targets.get(pid, {})
        target_types = target.get("hedef_tipler", p)
        target_counts[pid] = int(target.get("hedef_toplam", sum(int(target_types.get(t, 0)) for t in HOURS)))
        deviations["toplam"] += abs(n - target_counts[pid])
        if ((strict or enforce_plan and policy.get("toplam_hard")) and n != target_counts[pid]
                or (targets or any(t in p for t in HOURS)) and n > target_counts[pid]):
            violations["plan"] += 1
        if pid in fixed_days:
            need = min(len(fixed_days[pid]), target_counts[pid]) - int(policy.get("gun_iskeleti_toleransi", 1))
            violations["plan"] += len(fixed_days[pid].intersection(days[pid])) < need
        type_caps[pid] = {}
        for t in HOURS:
            diff = abs(by_type[t] - int(target_types.get(t, 0)))
            deviations["gun_tipi"] += diff
            if enforce_plan and diff > tol_type:
                violations["plan"] += 1
            if pid in locks:
                type_caps[pid][t] = int(locks[pid].get(t, 0))
                violations["kilitli_hedef"] += by_type[t] != type_caps[pid][t]
            elif enforce_plan:
                type_caps[pid][t] = int(target_types.get(t, 0)) + tol_type
            else:
                type_caps[pid][t] = len(types)
        for r, value in target.get("gorev_kotalari", p.get("gorevKotalari", {})).items():
            diff = abs(by_role[_role(r)] - int(value))
            deviations["gorev"] += diff
            if (enforce_plan and diff > (tol_role if int(value) else 0)
                    or not enforce_plan and int(value) > 0 and by_role[_role(r)] > int(value)):
                violations["plan"] += 1
        for r, value in quotas.get(pid, {}).items():
            violations["kota"] += by_role[_role(r)] != int(value)
        k = restrictions.get(pid, {})
        if k.get("nobetSayisi"):
            limits = k["nobetSayisi"]
            violations["min_max"] += not limits["min"] <= n <= limits["max"]
        for role, limits in backup_limits.items():
            if pid in pools.get(role, ()) and role != _role(k.get("gorevAdi")):
                violations["kota"] += not limits.get("min", 0) <= by_role[role] <= limits.get("max", 31)
        dist = k.get("gunTipiDagilimi") or {}
        if any(int(v) for v in dist.values()):
            actual = Counter(types[d] for d, s in days[pid].items() if roles[s] == _role(k["gorevAdi"]))
            violations["kota"] += sum(actual[t] > int(dist.get(t, 0)) for t in HOURS)

    # Rebuild group matches from actual physical cells, independently of the
    # backend's counters. A report target is kept separate from upper bounds.
    reports = {frozenset(map(normalize_id, g["personel_ids"])): g
               for g in stats.get("birlikte_gruplar", []) if "personel_ids" in g}
    groups, separate = [], set()
    soft_separate = 0
    for rule in req.get("kurallar", []):
        raw = rule.get("kisiler") or rule.get("personelIds") or [rule.get(k) for k in ("p1", "p2", "p3")]
        members = tuple(dict.fromkeys(normalize_id(k) for k in raw if k not in (None, "")))
        if len(members) < 2 or set(members) - people.keys():
            violations["kural_uyesi"] += 1
            continue
        together = rule["tur"] == "birlikte"
        mode = str(rule.get("politika") or ("soft" if together else "kullanici_onayli")).strip().lower()
        never = _enabled(rule.get("aslaGevsetme")) or mode == "hard"
        soft = mode == "soft" and not never
        if together:
            groups.append((members, never))
        for a, b in combinations(members, 2):
            if not together and not soft:
                separate.add(frozenset((a, b)))
            for d in types:
                left, right = days[a].get(d), days[b].get(d)
                if together:
                    if soft or (mode == "kullanici_onayli" and not never
                                and ((a, d) in exceptions or (b, d) in exceptions)):
                        continue
                    violations["zorunlu_birlikte"] += (
                        (left is None) != (right is None)
                        or left is not None and families[left] != families[right])
                elif left is not None and right is not None and separation_conflict(left, right):
                    if soft:
                        soft_separate += 1
                    else:
                        violations["ayri"] += 1

    def can_share(members, day):
        # Match every member to a distinct slot in one family. Manual cells
        # and hard separate pairs can also remove an otherwise available date.
        fixed = {p for p, d, _ in manual if d == day}
        if len(kvc & fixed.union(members)) > 2:
            return False

        def place(i, chosen):
            if i == len(members):
                return True
            pid = members[i]
            for s in slots:
                if s in chosen or (chosen and families[s] != families[chosen[0]]):
                    continue
                if not authorized(pid, day, s) or (day in blocked[pid] and (pid, day, s) not in approved):
                    continue
                if any((d == day and (slot == s) != (p == pid))
                       or (pid == p and conflict(pid, day, d)) for p, d, slot in manual):
                    continue
                if any(separation_conflict(s, other) and frozenset((pid, p)) in separate
                       for p, other in zip(members, chosen)):
                    continue
                if place(i + 1, chosen + (s,)):
                    return True
            return False
        return place(0, ())

    details, discrepancies = [], Counter()
    for no, (members, never) in enumerate(groups, 1):
        possible = [d for d in types if all(
            (d not in blocked[p] or any((p, d, s) in approved for s in slots))
            and (never or (p, d) not in exceptions) for p in members)]
        measured = sum(all(d in days[p] for p in members)
                       and len({families[days[p][d]] for p in members}) == 1
                       for d in possible)
        matched = [d for d in possible if can_share(members, d)]
        caps = {t: min(type_caps[p][t] for p in members) for t in HOURS}
        upper = _capacity(matched, types, caps, gap, lambda a, b: any(conflict(p, a, b) for p in members))
        member_limit = min(target_counts[p] for p in members)
        upper = min(upper, member_limit)
        reported = reports.get(frozenset(members), {})
        target = int(reported.get("hedef_gun_sayisi", member_limit))
        if measured != int(reported.get("uyumlu_gun_sayisi", measured)):
            discrepancies["birlikte"] += 1
        details.append({"grup": no, "uye": len(members), "hedef": target,
                        "en_dusuk_kisi_hedefi": member_limit, "ortak_gun": len(possible),
                        "aile_ve_manuel_uygun": len(matched), "tip_ust_siniri": sum(caps.values()),
                        "ust_sinir": upper, "gerceklesen": measured})
    total_target = sum(g["hedef"] for g in details)
    total_matches = sum(g["gerceklesen"] for g in details)
    credited = sum(min(g["gerceklesen"], g["hedef"]) for g in details)
    total = len(types) * len(jobs)
    summary = _summary(req, types, days, hours)
    reported_cv = (stats.get("kalite_skoru") or {}).get("saat_adaleti")
    if reported_cv is not None and abs(float(reported_cv) - summary["aylik"]["saat"]["sapma_yuzde"]) > 0.055:
        discrepancies["saat_adaleti"] += 1
    for key, expected in (("toplam_atama", len(grid)), ("bos_slot_sayisi", total - len(grid)),
                          ("toplam_slot", total)):
        if int(stats.get(key, expected)) != expected:
            discrepancies[key] += 1
    return {
        "gecerli": result.get("basari") is True and not any(violations.values()) and len(grid) == total,
        "personel": len(people), "toplam_slot": total, "atama": len(grid),
        "bos_slot": total - len(grid), "doluluk_yuzde": round(100 * len(grid) / total, 2),
        "ihlaller": dict(violations), "hedef_sapmalari": dict(deviations),
        "esnek_ayri_cakisma": soft_separate, "rapor_farklari": dict(discrepancies),
        "saat_degerleri": hours, **summary,
        "birlikte": {"hedef": total_target, "gerceklesen": total_matches,
                     "hedefte_karsilanan": credited,
                     "basari_yuzde": round(100 * credited / total_target, 2) if total_target else None,
                     "gruplar": details},
        "sure_ms": int(result.get("sureMs", 0)),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", nargs="?")
    args = parser.parse_args()
    try:
        raw = Path(args.file).read_bytes() if args.file else sys.stdin.buffer.read()
        data = json.loads(raw.decode("utf-8-sig"))
        report = verify_schedule(data["request"], data["result"])
    except (OSError, ValueError, TypeError, KeyError, AttributeError, IndexError, StopIteration, ArithmeticError):
        print('{"hata":"Girdi okunamadi veya istek/yanit yapisi gecersiz."}', file=sys.stderr)
        return 2
    print(json.dumps(report, ensure_ascii=True))
    return 0 if report["gecerli"] else 1


if __name__ == "__main__":
    sys.exit(main())
