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


def _num_or_none(v: Any) -> float | None:
    return float(v) if isinstance(v, (int, float)) else None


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
        ctx = entry_ana.get("contexte_match") or {}
        siege = bool(ctx.get("match_ouvert_over"))

        raw_j = entry_ana.get("joueurs") or entry_ana.get("joueurs_bruts") or []
        joueurs_iter = list(raw_j.values()) if isinstance(raw_j, dict) else (raw_j if isinstance(raw_j, list) else [])

        for j in joueurs_iter:
            if not isinstance(j, dict):
                continue
            poste = str(j.get("poste") or "").upper()
            statut_compo = str(j.get("statut_compo") or "").upper()
            notes = j.get("notes") or {}
            flags = j.get("flags") or {}

            sur_terrain = (not termine) and ("TITULAIRE" in statut_compo or bool(flags.get("super_sub")))
            penalty_ok = bool(flags.get("penalty_taker"))
            cpa_ok = bool(flags.get("cpa_taker"))

            tirs_surf = 1 if float(notes.get("tirs_surface") or 0) >= 7.0 else 0
            tirs_cadres = 1 if float(notes.get("tirs_cadres_90") or 0) >= 7.0 else 0
            passes_cles = 2 if float(notes.get("passes_cles") or 0) >= 6.0 else 0
            centres_dang = 1 if float(notes.get("creativite_xa") or 0) >= 6.0 else 0
            cibles_tete = 1 if bool(flags.get("jeu_aerien_fort")) else 0

            profils_cotes: list[tuple[ProfilAlerte, float | None, bool, bool]] = [
                ("BUTEUR", _num_or_none(j.get("cote_winamax") or j.get("cote")), True, False),
                ("PASSEUR", _num_or_none(j.get("cote_passeur")), False, True),
                ("DECISIF", _num_or_none(j.get("cote_decisif")), True, True),
            ]
            if poste in ("MIL", "MOD", "MOG", "MOC"):
                profils_cotes = [profils_cotes[1], profils_cotes[2], profils_cotes[0]]

            for profil, cote_val, rb, rp in profils_cotes:
                if cote_val is None:
                    continue
                s = StatsFenetre(
                    minute=minute,
                    score_dom=score_dom,
                    score_ext=score_ext,
                    statut=statut,
                    age_secondes=age_sec,
                    source_score=str(entry_ana.get("maj") or "joueurs_bruts"),
                    joueur_sur_terrain=sur_terrain,
                    role_buteur=rb,
                    role_passeur=rp,
                    tireur_penalty=penalty_ok,
                    tireur_cpa=cpa_ok,
                    tirs_surface=tirs_surf,
                    tirs_cadres=tirs_cadres,
                    passes_cles=passes_cles,
                    centres_dangereux=centres_dang,
                    cibles_tete_dans_surface=cibles_tete,
                    siege_equipe=siege,
                    cote_indicative=cote_val,
                    cote_reelle=cote_val,
                    marche_disponible=True,
                    date_str=date_str,
                    match=match,
                    competition=str(entry_live.get("competition") or entry_ana.get("competition") or ""),
                    equipe=str(j.get("equipe") or ""),
                    joueur=str(j.get("nom") or ""),
                    extras={"xg_90_note": notes.get("xg_90"), "creativite_xa_note": notes.get("creativite_xa")},
                )
                res = moteur.traiter_candidat(profil, s, shadow_mode=True)
                raisons[res["raison"]] += 1
                lines.append(f"{now.isoformat(timespec='seconds')} | {match} | {j.get('nom')} | {profil} | {res}")

    log_path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
    print(f"MATCH_HITS={hits}/{len(live)} | RAISONS={dict(raisons)}", flush=True)


if __name__ == "__main__":
    run_shadow()
