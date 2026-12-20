from __future__ import annotations

import json
from collections import Counter
from datetime import datetime
from pathlib import Path

from alertes_unifiees import MoteurAlertesUnifie, ProfilAlerte, StatsFenetre


def _age_depuis_hhmmss(maj_live: str | None, now: datetime) -> int:
    if not maj_live or not isinstance(maj_live, str):
        return 999999
    try:
        t = datetime.strptime(maj_live.strip(), "%H:%M:%S").time()
    except ValueError:
        return 999999
    dt = now.replace(hour=t.hour, minute=t.minute, second=t.second, microsecond=0)
    if dt > now + (now - now.replace(hour=0, minute=0, second=0, microsecond=0)):
        return 999999
    diff = int((now - dt).total_seconds())
    if diff < -3600:
        diff += 86400
    return max(0, diff)


def _profil_depuis_role(role: str) -> ProfilAlerte:
    r = (role or "").lower()
    if "passeur" in r and "buteur" in r:
        return "DECISIF"
    if "passeur" in r or "créateur" in r or "createur" in r:
        return "PASSEUR"
    return "BUTEUR"


def main() -> None:
    base = Path("/home/ubuntu/radar")
    live = json.loads((base / "live_buteur.json").read_text(encoding="utf-8"))
    ana = json.loads((base / "analyses_buteur.json").read_text(encoding="utf-8"))

    now = datetime.now()
    moteur = MoteurAlertesUnifie()
    stats_raisons = Counter()
    shadow_ok = 0

    for cle_live, entry_live in live.items():
        if not isinstance(entry_live, dict):
            continue
        match = entry_live.get("match") or cle_live.split("|", 1)[-1]
        date_str = entry_live.get("date") or cle_live.split("|", 1)[0]
        termine = bool(entry_live.get("termine"))
        statut = "TERMINE" if termine else "EN_COURS"
        minute = int(entry_live.get("minute") or 0)
        score_dom = int(entry_live.get("score_dom") or 0)
        score_ext = int(entry_live.get("score_ext") or 0)
        age_sec = _age_depuis_hhmmss(entry_live.get("maj_live"), now)

        entry_ana = ana.get(match, {}) if isinstance(ana, dict) else {}
        joueurs = entry_ana.get("joueurs") or []
        source_score = str(entry_ana.get("slug_esp") or entry_ana.get("id_esp") or "live")

        for j in joueurs:
            if not isinstance(j, dict):
                continue
            role_txt = str(j.get("role") or "")
            profil = _profil_depuis_role(role_txt)
            cote = j.get("cote")
            cote_val = float(cote) if isinstance(cote, (int, float)) else None

            s = StatsFenetre(
                minute=minute,
                score_dom=score_dom,
                score_ext=score_ext,
                statut=statut,
                age_secondes=age_sec,
                source_score=source_score,
                joueur_sur_terrain=not termine,
                role_buteur=("buteur" in role_txt.lower() or profil == "DECISIF"),
                role_passeur=("passeur" in role_txt.lower() or profil == "DECISIF"),
                cote_indicative=cote_val,
                cote_reelle=cote_val,
                marche_disponible=cote_val is not None,
                date_str=date_str,
                match=match,
                competition=str(entry_live.get("competition") or entry_ana.get("competition") or ""),
                equipe=str(j.get("equipe") or ""),
                joueur=str(j.get("nom") or ""),
            )
            res = moteur.traiter_candidat(profil, s, shadow_mode=True)
            stats_raisons[res["raison"]] += 1
            if res["raison"] == "shadow_mode":
                shadow_ok += 1

    print(f"SHADOW_OK_TOTAL={shadow_ok} | REPARTITION={dict(stats_raisons)}", flush=True)


if __name__ == "__main__":
    main()
