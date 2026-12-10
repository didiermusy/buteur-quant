import os
import re
import json
import time
import urllib.request
from datetime import date, datetime
from zoneinfo import ZoneInfo

from google import genai
from google.genai import types
import moteur_buteur as mb

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
FICHIER_CONFIG = os.path.join(BASE_DIR, "config_buteur.json")
FICHIER_ANALYSES = os.path.join(BASE_DIR, "analyses_buteur.json")
FICHIER_LIVE = os.path.join(BASE_DIR, "live_buteur.json")
FICHIER_COTES_COMBIS = os.path.join(BASE_DIR, "cotes_combis_buteur.json")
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


def _extraire_json_propre(texte: str) -> dict:
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", texte, re.DOTALL)
    brut = m.group(1) if m else texte
    d, f = brut.find("{"), brut.rfind("}")
    if d != -1 and f != -1:
        brut = brut[d:f + 1]
    return json.loads(brut)


def _us_vers_dec(ml):
    try:
        v = float(ml)
        if v == 0:
            return None
        return round(1.0 + (v / 100.0), 2) if v > 0 else round(1.0 + (100.0 / abs(v)), 2)
    except Exception:
        return None


def _est_match_ultra_ouvert(comp_espn: dict, seuil_over: float = 1.75, seuil_fav: float = 1.55) -> bool:
    odds_list = comp_espn.get("odds") or []
    if not odds_list:
        return True

    o = odds_list[0]
    ou_line = o.get("overUnder")
    over_dec = _us_vers_dec(o.get("overOdds"))
    home_dec = _us_vers_dec((o.get("homeTeamOdds") or {}).get("moneyLine"))
    away_dec = _us_vers_dec((o.get("awayTeamOdds") or {}).get("moneyLine"))

    if ou_line is not None and float(ou_line) >= 2.75:
        return True
    if ou_line is not None and float(ou_line) == 2.5 and over_dec is not None and over_dec <= seuil_over:
        return True
    if (home_dec is not None and home_dec <= seuil_fav) or (away_dec is not None and away_dec <= seuil_fav):
        return True
    if ou_line is None and home_dec is None and away_dec is None:
        return True
    return False


def _recuperer_affiches_jour_espn(dt_cible: date, ligues_choisies: list) -> list:
    date_iso = dt_cible.strftime("%Y%m%d")
    affiches = []
    filtre_actif = set(ligues_choisies) if ligues_choisies else set(mb.TOUS_NOMS_LIGUES)
    for slug, nom_ligue in mb.LIGUES_ESPN_BUTEUR:
        if nom_ligue not in filtre_actif:
            continue
        try:
            data = mb.espn_scoreboard_json(slug, date_iso, timeout=3.0)
            for ev in data.get("events", []):
                comp0 = (ev.get("competitions") or [{}])[0]
                if not _est_match_ultra_ouvert(comp0):
                    continue
                compx = comp0.get("competitors", [])
                home = next((c["team"]["displayName"] for c in compx if c.get("homeAway") == "home"), "")
                away = next((c["team"]["displayName"] for c in compx if c.get("homeAway") == "away"), "")
                dt_raw = ev.get("date", "")
                heure_fr = ""
                if dt_raw:
                    try:
                        dt_utc = datetime.strptime(dt_raw[:16], "%Y-%m-%dT%H:%M").replace(tzinfo=ZoneInfo("UTC"))
                        heure_fr = dt_utc.astimezone(ZoneInfo("Europe/Paris")).strftime("%H:%M")
                    except Exception:
                        pass
                if home and away:
                    affiches.append({
                        "match": f"{home} - {away}",
                        "competition": nom_ligue,
                        "heure": heure_fr,
                    })
        except Exception:
            continue
    return sorted(affiches, key=lambda x: x.get("heure") or "99:99")


def _auditer_match_autonome(client, modele: str, match_nom: str, competition: str, date_str: str, heure_str: str) -> dict:
    prompt = f"""
Agis comme un analyste quantitatif senior spécialisé dans la prédiction de buteurs et passeurs décisifs au football.
Recherche sur le web les données réelles à jour (cotes françaises ANJ / Winamax / Betclic / Unibet) pour :
- Match : {match_nom} ({competition}) — Date : {date_str} à {heure_str}
- Mode : PRÉ-MATCH

Analyse les 8 à 10 joueurs offensifs majeurs des deux équipes. Vérifie impérativement les blessés, suspendus et compositions probables ou officielles.
Renseigne également le contexte du match :
- "match_ouvert_over": true si match à fort potentiel de buts (Over 2,5 / 3,5 attendu, défenses perméables, rythme élevé)
- "match_ferme_under": true si match fermé/tactique à faible score attendu (Under 2,5)
- "domicile_favori": true si l'équipe à domicile est nettement favorite à marquer plusieurs buts

Réponds UNIQUEMENT en JSON strict :
{{
  "compos_officielles_trouvees": false,
  "source_compo": "Source",
  "contexte_match": {{
    "match_ouvert_over": true,
    "match_ferme_under": false,
    "domicile_favori": true,
    "arbitre_strict_penalties": false,
    "meteo_difficile": false
  }},
  "joueurs": [
    {{
      "nom": "Nom",
      "equipe": "Équipe",
      "poste": "BU / AG / AD / MOC",
      "statut_compo": "TITULAIRE PROBABLE",
      "cote_winamax": 2.45,
      "cote_decisif": 1.72,
      "cote_passeur": 4.20,
      "notes": {{
        "tirs_surface": 8.4,
        "xg_90": 8.2,
        "duel_defensif": 7.8,
        "minutes_attendues": 9.0,
        "forme_recente": 8.5,
        "tirs_cadres_90": 8.1,
        "creativite_xa": 7.6,
        "passes_cles": 7.5,
        "qualite_service": 8.0,
        "importance_match": 8.5,
        "historique_adversaire": 7.5,
        "momentum_equipe": 8.4
      }},
      "flags": {{
        "penalty_taker": true,
        "cpa_taker": false,
        "super_sub": false,
        "domicile_favori": true,
        "jeu_aerien_fort": false,
        "gardien_adverse_fragile": false,
        "fatigue_europe": false,
        "retour_blessure": false
      }},
      "justification_courte": "Synthèse chiffrée en 1 ligne"
    }}
  ]
}}
"""
    resp = client.models.generate_content(
        model=modele,
        contents=prompt,
        config=types.GenerateContentConfig(
            tools=[types.Tool(google_search=types.GoogleSearch())],
            temperature=0.0,
            seed=42,
        ),
    )
    data = _extraire_json_propre(resp.text)
    compos_ok = bool(data.get("compos_officielles_trouvees", False))
    ctx = data.get("contexte_match") or {}
    joueurs_bruts = data.get("joueurs") or []

    res_calc = mb.analyser_match_buteurs(
        match_nom=match_nom, competition=competition, date_match=date_str,
        joueurs_bruts=joueurs_bruts, contexte_match=ctx, mode_h60=compos_ok,
    )
    res_calc["source_compo"] = data.get("source_compo", "")
    res_calc["heure"] = heure_str

    cotes_mem = mb.charger_json_local(FICHIER_COTES_COMBIS)
    a_maj_cotes = False
    for jb in joueurs_bruts:
        nom_j = str(jb.get("nom", "")).strip()
        cb = float(jb.get("cote_winamax") or 0.0)
        cd = float(jb.get("cote_decisif") or 0.0)
        cp = float(jb.get("cote_passeur") or 0.0)
        if nom_j and (cb >= 1.15 or cd >= 1.13 or cp >= 1.50):
            cotes_mem[f"{date_str}|{match_nom}|{nom_j}"] = {"buteur": cb, "decisif": cd, "passeur": cp}
            a_maj_cotes = True
    if a_maj_cotes:
        mb.sauver_json_local(FICHIER_COTES_COMBIS, cotes_mem)

    return {
        "match": match_nom, "competition": competition, "date": date_str, "heure": heure_str,
        "joueurs_bruts": joueurs_bruts, "contexte_match": ctx, "resultat": res_calc,
        "maj": mb.maintenant_fr().strftime("%H:%M"),
    }


def _nettoyer_buteurs_valides(buteurs_liste: list) -> list:
    propres = []
    mots_rates = ("missed", "rate", "raté", "saved", "arrêt", "arret", "post", "poteau", "bar", "barred", "no goal", "refus", "annul")
    for item in (buteurs_liste or []):
        txt = str(item or "")
        low = txt.lower()
        if "pen" in low and any(m in low for m in mots_rates):
            continue
        if any(m in low for m in ("missed penalty", "penalty missed", "penalty saved", "penalty raté", "penalty arrêté")):
            continue
        propres.append(txt)
    return propres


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
    buteurs_liste = _nettoyer_buteurs_valides(list((live_existant or {}).get("buteurs_live_liste") or []))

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
            buteurs_liste = _nettoyer_buteurs_valides(espn_data["buteurs_live_liste"])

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
                remplace_l = bool(st_e.get("remplace", False))
                if tirs_tot > old_t:
                    delta_10m = tirs_tot - old_t
                    ts_dernier_tir = now_ts

        if sd == 0 and se == 0 and buts_l > 0:
            buts_l = 0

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
        if remplace_l:
            row_j["Conseil Live"] = "🔄 Remplacé"
        else:
            tier_r, _, m_cons = mb.evaluer_2_radars_live(row_j, m_cur, sd, se, faits, val_analyse["match"])
            row_j["Conseil Live"] = f"[{tier_r}] {m_cons}" if tier_r else "⏸ Observation"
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


def _envoyer_ntfy_rapide(topic: str, titre: str, message: str, priorite: str = "high"):
    if not topic:
        return
    try:
        url = f"https://ntfy.sh/{topic.strip()}"
        req = urllib.request.Request(
            url,
            data=message.encode("utf-8"),
            headers={
                "Title": titre.encode("utf-8", errors="ignore").decode("latin-1", errors="ignore"),
                "Priority": priorite,
            },
            method="POST",
        )
        urllib.request.urlopen(req, timeout=3.0)
    except Exception:
        pass


def _notifier_nouvelles_alertes(tous_live: dict, alertes_deja_vues: set, ntfy_topic: str):
    if not ntfy_topic:
        return
    for _, lv in (tous_live or {}).items():
        if lv.get("termine"):
            continue
        match_nom = lv.get("match", "")
        min_l = lv.get("minute", 0)
        score_str = f"{lv.get('score_dom', 0)}-{lv.get('score_ext', 0)}"
        for j in lv.get("classement_live", []):
            if j.get("Remplacé"):
                continue
            cons = str(j.get("Conseil Live") or "")
            if cons.startswith("[+++]") or cons.startswith("[++]"):
                cle_alerte = f"{match_nom}|{j.get('Joueur')}|{cons}"
                if cle_alerte not in alertes_deja_vues:
                    alertes_deja_vues.add(cle_alerte)
                    _envoyer_ntfy_rapide(
                        topic=ntfy_topic,
                        titre=f"LIVE BUTEUR ({min_l}') • {match_nom}",
                        message=f"{j.get('Joueur')} ({score_str}) -> {cons} | Score {j.get('Score Live')}",
                    )


def executer_cycle_autonome(auditer_nouveaux: bool = True, persister_disque: bool = True, alertes_vues: set | None = None):
    cfg = mb.charger_json_local(FICHIER_CONFIG)
    ntfy_topic = os.environ.get("NTFY_TOPIC") or cfg.get("ntfy_topic", "")
    gemini_key = os.environ.get("GEMINI_API_KEY") or cfg.get("api_key", "")
    ligues_def = ["Ligue 1", "Premier League", "La Liga", "Serie A", "Bundesliga", "Ligue des Champions", "Europa League", "Conference League"]
    ligues = cfg.get("ligues_choisies") or ligues_def

    now_fr = mb.maintenant_fr()
    date_str = now_fr.strftime("%d/%m/%Y")
    dt_cible = now_fr.date()

    tous_a = mb.charger_json_local(FICHIER_ANALYSES)
    tous_l = mb.charger_json_local(FICHIER_LIVE)
    a_bouge = False
    match_actif = False

    if auditer_nouveaux and gemini_key:
        affiches = _recuperer_affiches_jour_espn(dt_cible, ligues)
        cli = genai.Client(api_key=gemini_key.strip())
        nb_aud = 0
        for af in affiches:
            if nb_aud >= 3:
                break
            cle_m = f"{date_str}|{af['match']}"
            if cle_m in tous_a:
                continue
            try:
                res_a = _auditer_match_autonome(
                    cli, "gemini-3.5-flash-lite", af["match"], af["competition"], date_str, af.get("heure", "")
                )
                tous_a[cle_m] = res_a
                a_bouge = True
                nb_aud += 1
                print(f"[AUTO-AUDIT] {af['match']} audite avec succes.")
            except Exception as e:
                print(f"[AUTO-AUDIT ERREUR] {af['match']}: {e}")

    for k_a, v_a in list(tous_a.items()):
        if v_a.get("date") != date_str:
            continue
        dt_ko = _parse_dt(v_a["date"], v_a.get("heure", ""))
        diff_min = ((now_fr - dt_ko).total_seconds() / 60.0) if dt_ko else 0.0

        if auditer_nouveaux and not (v_a.get("resultat") or {}).get("mode_h60") and -75 <= diff_min <= 120:
            comp_r = mb.recuperer_compos_espn_auto(v_a["match"], dt_cible, v_a.get("competition", ""))
            if comp_r and comp_r.get("compos_publiees"):
                v_a = mb.appliquer_verdict_compos_sur_analyse(v_a, comp_r)
                tous_a[k_a] = v_a
                a_bouge = True

        lv_prev = tous_l.get(k_a)
        ts_fin = float((lv_prev or {}).get("ts_termine") or 0.0)
        en_fenetre_live = (-5 <= diff_min <= 165) or (lv_prev and not lv_prev.get("termine"))
        en_verif_post = bool(lv_prev and lv_prev.get("termine") and ts_fin > 0 and (time.time() - ts_fin) < 900)

        if en_fenetre_live or en_verif_post:
            if en_fenetre_live:
                match_actif = True
            lv_new = _recalculer_match_live(v_a, lv_prev)
            tous_l[k_a] = lv_new
            a_bouge = True

    if alertes_vues is not None:
        _notifier_nouvelles_alertes(tous_l, alertes_vues, ntfy_topic)

    if persister_disque and a_bouge:
        mb.sauver_json_local(FICHIER_ANALYSES, mb.purger_anciens_matchs(tous_a))
        mb.sauver_json_local(FICHIER_LIVE, mb.purger_anciens_matchs(tous_l))
        mb.synchroniser_radars_et_bilan(
            tous_live=tous_l,
            date_str=date_str,
            histo_path=FICHIER_HISTO,
            bilan_path=FICHIER_BILAN,
            ligues_choisies=ligues,
            ntfy_topic="",
            cold_start_silencieux=True,
        )

    return match_actif


if __name__ == "__main__":
    vues = set()
    debut_run = time.time()
    # Boucle rapide (~8s d'intervalle) pendant max 210s tant qu'il y a des matchs actifs
    for i in range(25):
        actif = executer_cycle_autonome(
            auditer_nouveaux=(i == 0),
            persister_disque=(i == 0 or i % 5 == 0 or i == 24),
            alertes_vues=vues,
        )
        if not actif and i > 0:
            break
        if (time.time() - debut_run) > 205:
            executer_cycle_autonome(auditer_nouveaux=False, persister_disque=True, alertes_vues=vues)
            break
        time.sleep(8)
