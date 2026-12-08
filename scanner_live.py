import os
import re
import time
from datetime import datetime
import moteur_buteur as mb

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
FICHIER_CONFIG = os.path.join(BASE_DIR, "config_buteur.json")
FICHIER_ANALYSES = os.path.join(BASE_DIR, "analyses_buteur.json")
FICHIER_LIVE = os.path.join(BASE_DIR, "live_buteur.json")
FICHIER_HISTO = os.path.join(BASE_DIR, "alertes_radar_histo.json")
FICHIER_BILAN = os.path.join(BASE_DIR, "bilan_lives.json")


def _parse_dt(date_str: str, heure_str: str):
    m = re.search(r"(\d{1,2})\s*[:hH]\s*(\d{2})", str(heure_str or ""))
    if not m:
        return None
    try:
        return datetime.strptime(str(date_str).strip(), "%d/%m/%Y").replace(
            hour=int(m.group(1)), minute=int(m.group(2)), second=0
        )
    except Exception:
        return None


def _recalculer_match_live(val_analyse: dict, live_existant: dict | None) -> dict:
    res_pm = val_analyse.get("resultat", {})
    joueurs_pm = res_pm.get("classement_complet", [])
    ctx_m = val_analyse.get("contexte_match") or {}
    est_over = bool(ctx_m.get("match_ouvert_over", False))
    bruts_map = {str(x.get("nom", "")).lower().strip(): x for x in val_analyse.get("joueurs_bruts", [])}

    m_cur = int((live_existant or {}).get("minute", 0))
    sd = int((live_existant or {}).get("score_dom", 0))
    se = int((live_existant or {}).get("score_ext", 0))
    faits = str((live_existant or {}).get("faits_match", ""))
    est_termine = bool((live_existant or {}).get("termine", False))
    ts_termine = float((live_existant or {}).get("ts_termine") or 0.0)
    buteurs_liste = list((live_existant or {}).get("buteurs_live_liste") or [])

    dt_m = datetime.strptime(val_analyse["date"].strip(), "%d/%m/%Y").date()
    espn_data = mb.recuperer_compos_espn_auto(
        val_analyse["match"], dt_m, competition_hint=val_analyse.get("competition", "")
    )
    if espn_data and espn_data.get("live_events"):
        if espn_data.get("minute_live"):
            m_cur = int(espn_data["minute_live"])
        sd = int(espn_data.get("score_dom", sd))
        se = int(espn_data.get("score_ext", se))
        if espn_data.get("faits_match"):
            faits = str(espn_data["faits_match"])
        if espn_data.get("termine"):
            est_termine = True
            if ts_termine == 0.0:
                ts_termine = time.time()
        if espn_data.get("buteurs_live_liste"):
            buteurs_liste = espn_data["buteurs_live_liste"]

    prev_map = {j["Joueur"]: j for j in (live_existant or {}).get("classement_live", [])}
    now_ts = time.time()
    stats_espn = (espn_data or {}).get("stats_joueurs_live") or {}
    live_rows = []

    for j in joueurs_pm:
        nom = j["Joueur"]
        jb = bruts_map.get(nom.lower().strip(), {})
        crea_xa = float((jb.get("notes") or {}).get("creativite_xa") or 6.5)
        pen_taker = bool((jb.get("flags") or {}).get("penalty_taker", False))
        sc_base = float(j.get("Score Buteur", 0.0))
        prev = prev_map.get(nom, {})

        tirs_cad = int(prev.get("Tirs Cadrés", 0))
        tirs_tot = int(prev.get("Tirs Totaux", 0))
        buts_l = int(prev.get("Buts Live", 0))
        passes_l = int(prev.get("Passes D Live", 0))
        cj_l = int(prev.get("Cartons Jaunes", 0))
        remplace_l = bool(prev.get("Remplacé", False))
        ts_dernier_tir = float(prev.get("Ts Dernier Tir") or 0.0)
        delta_10m = 0

        for k_e, st_e in stats_espn.items():
            if mb.meme_joueur(nom, k_e):
                old_t = tirs_tot
                tirs_cad = max(tirs_cad, int(st_e.get("tirs_cadres", 0)))
                tirs_tot = max(tirs_tot, int(st_e.get("tirs_totaux", 0)))
                buts_l = max(buts_l, int(st_e.get("buts", 0)))
                passes_l = max(passes_l, int(st_e.get("passes_d", 0)))
                cj_l = max(cj_l, int(st_e.get("cartons_jaunes", 0)))
                remplace_l = remplace_l or bool(st_e.get("remplace", False))
                if tirs_tot > old_t:
                    delta_10m = tirs_tot - old_t
                    ts_dernier_tir = now_ts

        if ts_dernier_tir > 0 and (now_ts - ts_dernier_tir) <= mb.DUREE_MEMOIRE_TIR_SEC:
            delta_10m = max(delta_10m, 1)

        bonus = 0.0
        if tirs_cad >= 2:
            bonus += 5.5
        elif tirs_cad == 1:
            bonus += 2.5
        if tirs_tot >= 4:
            bonus += 2.0
        if "siège" in faits.lower():
            bonus += 3.5
        if "rouge" in faits.lower():
            bonus += 7.0
        if abs(sd - se) == 1 and m_cur >= 50:
            bonus += 5.5
        if "super-sub" in str(j.get("Contexte", "")).lower() and m_cur >= 46:
            bonus += 4.5
        if est_over:
            bonus += 2.0
        if pen_taker:
            bonus += 2.0

        malus = 0.0
        if m_cur > 70:
            malus += (m_cur - 70) * 0.85
        elif m_cur > 55:
            malus += (m_cur - 55) * 0.35
        elif m_cur > 35:
            malus += (m_cur - 35) * 0.15
        if cj_l >= 1 and 38 <= m_cur <= 74:
            malus += 6.5

        sc_live = round(max(1.0, min(99.5, sc_base + bonus - malus)), 1)
        cb_pm = float(j.get("Cote Buteur") or 2.40)
        cote_live = round(max(1.35, cb_pm * (1.0 + max(0, m_cur - 15) * 0.011)), 2)

        row_j = {
            "Joueur": nom,
            "Équipe": j["Équipe"],
            "Score Pré-Match": sc_base,
            "Score Live": sc_live,
            "Évolution": round(sc_live - sc_base, 1),
            "Créativité xA": crea_xa,
            "Cote Buteur": cb_pm,
            "Cote Buteur Live": cote_live,
            "Tirs Cadrés": tirs_cad,
            "Tirs Totaux": tirs_tot,
            "Delta Tirs 10m": delta_10m,
            "Ts Dernier Tir": ts_dernier_tir,
            "Buts Live": buts_l,
            "Passes D Live": passes_l,
            "Cartons Jaunes": cj_l,
            "Remplacé": remplace_l,
            "Match Ouvert": est_over,
            "Penalty Taker": pen_taker,
            "Contexte": j.get("Contexte", ""),
        }
        tier_r, _, m_cons = mb.evaluer_2_radars_live(row_j, m_cur, sd, se, faits, val_analyse["match"])
        row_j["Conseil Live"] = "🔄 Remplacé" if remplace_l else (f"[{tier_r}] {m_cons}" if tier_r else "⏸ Observation")
        live_rows.append(row_j)

    live_rows.sort(key=lambda x: x["Score Live"], reverse=True)
    return {
        "match": val_analyse["match"],
        "competition": val_analyse["competition"],
        "date": val_analyse["date"],
        "heure": val_analyse.get("heure", ""),
        "minute": m_cur,
        "score_dom": sd,
        "score_ext": se,
        "faits_match": faits,
        "buteurs_live_liste": buteurs_liste,
        "termine": est_termine,
        "ts_termine": ts_termine,
        "classement_live": live_rows,
        "maj_live": mb.maintenant_fr().strftime("%H:%M:%S"),
    }


def executer_cycle_autonome():
    cfg = mb.charger_json_local(FICHIER_CONFIG)
    ntfy_topic = os.environ.get("NTFY_TOPIC") or cfg.get("ntfy_topic", "")
    ligues = cfg.get("ligues_choisies") or mb.TOUS_NOMS_LIGUES

    now_fr = mb.maintenant_fr()
    date_str = now_fr.strftime("%d/%m/%Y")
    dt_cible = now_fr.date()

    tous_a = mb.charger_json_local(FICHIER_ANALYSES)
    tous_l = mb.charger_json_local(FICHIER_LIVE)
    a_bouge = False

    for k_a, v_a in list(tous_a.items()):
        if v_a.get("date") != date_str:
            continue
        dt_ko = _parse_dt(v_a["date"], v_a.get("heure", ""))
        diff_min = ((now_fr - dt_ko).total_seconds() / 60.0) if dt_ko else 0.0

        # Mise à jour auto H-60
        if not (v_a.get("resultat") or {}).get("mode_h60") and -75 <= diff_min <= 120:
            comp_r = mb.recuperer_compos_espn_auto(v_a["match"], dt_cible, v_a.get("competition", ""))
            if comp_r and comp_r.get("compos_publiees"):
                v_a = mb.appliquer_verdict_compos_sur_analyse(v_a, comp_r)
                tous_a[k_a] = v_a
                a_bouge = True

        # Scan direct + double vérification post-match (+15 min pour passes décisives)
        lv_prev = tous_l.get(k_a)
        ts_fin = float((lv_prev or {}).get("ts_termine") or 0.0)
        en_fenetre_live = (-5 <= diff_min <= 165) or (lv_prev and not lv_prev.get("termine"))
        en_verif_post = bool(lv_prev and lv_prev.get("termine") and ts_fin > 0 and (time.time() - ts_fin) < 900)

        if en_fenetre_live or en_verif_post:
            lv_new = _recalculer_match_live(v_a, lv_prev)
            tous_l[k_a] = lv_new
            a_bouge = True

    if a_bouge:
        mb.sauver_json_local(FICHIER_ANALYSES, mb.purger_anciens_matchs(tous_a))
        mb.sauver_json_local(FICHIER_LIVE, mb.purger_anciens_matchs(tous_l))

    mb.synchroniser_radars_et_bilan(
        tous_live=tous_l,
        date_str=date_str,
        histo_path=FICHIER_HISTO,
        bilan_path=FICHIER_BILAN,
        ligues_choisies=ligues,
        ntfy_topic=ntfy_topic,
        cold_start_silencieux=False,
    )


if __name__ == "__main__":
    # Boucle de 2 passages espacés de 28 secondes dans un même job cron GitHub Actions
    for i in range(2):
        executer_cycle_autonome()
        if i == 0:
            time.sleep(28)
