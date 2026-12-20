from __future__ import annotations

import json
import re
import unicodedata
from collections import Counter
from datetime import datetime
from pathlib import Path

from alertes_unifiees import MoteurAlertesUnifie, ProfilAlerte, StatsFenetre


def _norm_match(txt: str) -> str:
    s = unicodedata.normalize("NFKD", txt or "").encode("ascii", "ignore").decode("ascii").lower()
    s = re.sub(r"\b\d{1,2}[/-]\d{1,2}[/-]\d{2,4}\b|\b\d{1,2}\s+\d{1,2}\s+\d{2,4}\b", " ", s)
    s = re.sub(r"\b(fc|cf|sc|ac|afc|sv|rb|sk|tsg)\b", " ", s)
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return " ".join(s.split())


def _age_hhmmss(maj_live: str | None, now: datetime) -> int:
    if not maj_live or not isinstance(maj_live, str):
        return 999999
    try:
        t = datetime.strptime(maj_live.strip(), "%H:%M:%S").time()
    except ValueError:
        return 999999
    dt = now.replace(hour=t.hour, minute=t.minute, second=t.second, microsecond=0)
    diff = int((now - dt).total_seconds())
    if diff < -3600:
        diff += 86400
    return max(0, diff)


def _profil_et_roles(role_txt: str) -> tuple[ProfilAlerte, bool, bool]:
    r = (role_txt or "").lower()
    is_decisif = "décisif" in r or "decisif" in r or ("passeur" in r and "buteur" in r)
    is_passeur = "passeur" in r or "créateur" in r or "createur" in r or "milieu" in r
    is_buteur = any(k in r for k in ("buteur", "penalty", "attaquant", "titulaire", "contre-attaque"))
    if is_decisif:
        return "DECISIF", True, True
    if is_passeur and not is_buteur:
        return "PASSEUR", False, True
    return "BUTEUR", True, False


def run_shadow(log_path: Path = Path("/home/ubuntu/radar/shadow_alerts.log")) -> None:
    base = Path("/home/ubuntu/radar")
    live = json.loads((base / "live_buteur.json").read_text(encoding="utf-8"))
    ana = json.loads((base / "analyses_buteur.json").read_text(encoding="utf-8"))

    ana_index = {_norm_match(k): v for k, v in ana.items() if isinstance(v, dict)}
    now = datetime.now()
    moteur = MoteurAlertesUnifie()
    raisons = Counter()
    hits = 0

    lines: list[str] = []
    for cle_live, entry_live in live.items():
        if not isinstance(entry_live, dict):
            continue
        match = entry_live.get("match") or cle_live.split("|", 1)[-1]
        date_str = entry_live.get("date") or cle_live.split("|", 1)[0]
        entry_ana = ana.get(match) or ana_index.get(_norm_match(match)) or {}
        if entry_ana:
            hits += 1

        termine = bool(entry_live.get("termine"))
        statut = "TERMINE" if termine else "EN_COURS"
        age_sec = _age_hhmmss(entry_live.get("maj_live"), now)
        score_dom = int(entry_live.get("score_dom") or 0)
        score_ext = int(entry_live.get("score_ext") or 0)
        minute = int(entry_live.get("minute") or 0)

        for j in entry_ana.get("joueurs") or []:
            if not isinstance(j, dict):
                continue
            role_txt = str(j.get("role") or "")
            profil, role_buteur, role_passeur = _profil_et_roles(role_txt)
            cote = j.get("cote")
            cote_val = float(cote) if isinstance(cote, (int, float)) else None

            s = StatsFenetre(
                minute=minute,
                score_dom=score_dom,
                score_ext=score_ext,
                statut=statut,
                age_secondes=age_sec,
                source_score=str(entry_ana.get("slug_esp") or entry_ana.get("id_esp") or "live"),
                joueur_sur_terrain=not termine,
                role_buteur=role_buteur,
                role_passeur=role_passeur,
                tireur_penalty="penalty" in role_txt.lower(),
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
            raisons[res["raison"]] += 1
            lines.append(f"{now.isoformat(timespec='seconds')} | {match} | {j.get('nom')} | {profil} | {res}")

    log_path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
    print(f"MATCH_HITS={hits}/{len(live)} | RAISONS={dict(raisons)}", flush=True)


if __name__ == "__main__":
    run_shadow()
