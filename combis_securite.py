from datetime import date, datetime
from typing import List, Tuple
from zoneinfo import ZoneInfo
import json, math, os, re
import moteur_buteur as mb

FICHIER_COTES_COMBIS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cotes_combis.json")


def maintenant_fr() -> datetime:
    return mb.maintenant_fr()

def _esc(val) -> str:
    return html.escape(str(val if val is not None else ""))

def _cle_tri_date(date_str: str) -> datetime:
    try:
        return datetime.strptime(str(date_str).strip(), "%d/%m/%Y")
    except Exception:
        return datetime.min

def _ligues_par_defaut() -> list:
    cibles = [
        "Ligue 1",
        "Premier League",
        "La Liga",
        "Serie A",
        "Bundesliga",
        "Ligue des Champions",
        "Europa League",
        "Conference League",
    ]
    trouvees = [
        nom for nom in TOUS_NOMS_LIGUES
        if any(c.lower() in nom.lower() or nom.lower() in c.lower() for c in cibles)
    ]
    return trouvees or list(TOUS_NOMS_LIGUES)

def _us_vers_dec(ml):
    """Convertit une cote américaine ESPN (+150 / -200) en cote décimale."""
    try:
        v = float(ml)
        if v == 0:
            return None
        return round(1.0 + (v / 100.0), 2) if v > 0 else round(1.0 + (100.0 / abs(v)), 2)
    except Exception:
        return None

def _est_match_ultra_ouvert(comp_espn: dict, seuil_over: float = 1.75, seuil_fav: float = 1.55) -> bool:
    """
    Pré-filtre gratuit sur les cotes ESPN avant tout appel IA :
    Conserve uniquement les matchs ultra-ouverts (Over/Under >= 2.75, Over 2.5 <= 1.75,
    ou gros favori <= 1.55) pour éliminer les matchs fermés à 0 €.
    """
    odds_list = comp_espn.get("odds") or []
    if not odds_list:
        return True  # Cotes non encore publiées : on conserve par sécurité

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

def recuperer_affiches_jour_espn(dt_cible: date, ligues_choisies: list = None) -> list:
    date_iso = dt_cible.strftime("%Y%m%d")
    affiches = []
    filtre_actif = set(ligues_choisies) if ligues_choisies else set(TOUS_NOMS_LIGUES)
    ligues_cibles = [(s, n) for s, n in LIGUES_ESPN_BUTEUR if n in filtre_actif]

    def _fetch_ligue(item):
        slug, nom_ligue = item
        res_local = []
        try:
            data = mb.espn_scoreboard_json(slug, date_iso, timeout=4.0)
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
                    res_local.append({
                        "match": f"{home} - {away}",
                        "competition": nom_ligue,
                        "heure": heure_fr,
                        "event_id": ev.get("id", ""),
                        "slug": slug,
                    })
        except Exception:
            pass
        return res_local

    if ligues_cibles:
        with ThreadPoolExecutor(max_workers=min(8, len(ligues_cibles))) as ex:
            for lot in ex.map(_fetch_ligue, ligues_cibles):
                affiches.extend(lot)
    return sorted(affiches, key=lambda x: x.get("heure") or "99:99")

def charger_config() -> dict:
    cfg = mb.charger_json_local(FICHIER_CONFIG)
    ligues_def = _ligues_par_defaut()
    ligues_sauv = cfg.get("ligues_choisies")
    if not isinstance(ligues_sauv, list) or not ligues_sauv:
        ligues_sauv = ligues_def
    else:
        ligues_sauv = [x for x in ligues_sauv if x in TOUS_NOMS_LIGUES] or ligues_def
    return {
        "api_key": cfg.get("api_key") or _lire_secret_streamlit("GEMINI_API_KEY", ""),
        "odds_api_key": cfg.get("odds_api_key") or _lire_secret_streamlit("ODDS_API_KEY", ""),
        "ntfy_topic": cfg.get("ntfy_topic") or _lire_secret_streamlit("NTFY_TOPIC", ""),
        "github_token": cfg.get("github_token") or _lire_secret_streamlit("GITHUB_TOKEN", ""),
        "github_repo": cfg.get("github_repo") or _lire_secret_streamlit("GITHUB_REPO", ""),
        "ligues_choisies": ligues_sauv,
        "audit_auto_actif": bool(cfg.get("audit_auto_actif", True)),
        "modele_ia": cfg.get("modele_ia") or "gemini-3.5-flash-lite",
    }

def sauvegarder_config(api_k: str, odds_k: str, ntfy_top: str, gh_tok: str, gh_repo: str, ligues_list: list, audit_auto: bool, modele_ia: str = "gemini-3.5-flash-lite"):
    mb.sauver_json_local(FICHIER_CONFIG, {
        "api_key": api_k.strip(),
        "odds_api_key": odds_k.strip(),
        "ntfy_topic": ntfy_top.strip(),
        "github_token": gh_tok.strip(),
        "github_repo": gh_repo.strip(),
        "ligues_choisies": ligues_list,
        "audit_auto_actif": bool(audit_auto),
        "modele_ia": modele_ia,
    })
    if gh_tok.strip() and gh_repo.strip():
        mb.sync_fichier_vers_github(FICHIER_CONFIG, "config_buteur.json", gh_tok.strip(), gh_repo.strip(), message_commit="update config_buteur.json")

def charger_analyses() -> dict: return mb.charger_json_local(FICHIER_ANALYSES)

def charger_live() -> dict: return mb.charger_json_local(FICHIER_LIVE)

def charger_cotes_combis() -> dict: return mb.charger_json_local(FICHIER_COTES_COMBIS)

def charger_jeux_joues() -> dict: return mb.charger_json_local(FICHIER_JEUX_JOUES)

def charger_bilan_lives() -> dict: return mb.charger_json_local(FICHIER_BILAN_LIVES)

def sauvegarder_analyse(cle: str, payload: dict):
    toutes = mb.purger_anciens_matchs(charger_analyses())
    toutes[cle] = payload
    mb.sauver_json_local(FICHIER_ANALYSES, toutes)
    _sync_gh(FICHIER_ANALYSES, "analyses_buteur.json", f"audit: {cle}")

def sauvegarder_live(cle: str, payload: dict):
    tous = mb.purger_anciens_matchs(charger_live())
    tous[cle] = payload
    mb.sauver_json_local(FICHIER_LIVE, tous)

def sauvegarder_live_lot(maj_dict: dict):
    if not maj_dict:
        return
    tous = mb.purger_anciens_matchs(charger_live())
    tous.update(maj_dict)
    mb.sauver_json_local(FICHIER_LIVE, tous)

def sauvegarder_cotes_combis(d: dict):
    cur = charger_cotes_combis()
    cur.update(d)
    mb.sauver_json_local(FICHIER_COTES_COMBIS, cur)

def basculer_jeu_joue(jeu_id: str, actif: bool, payload: dict = None):
    tous = charger_jeux_joues()
    if actif and payload:
        if jeu_id not in tous:
            payload_save = dict(payload)
            payload_save["ajoute_a"] = maintenant_fr().strftime("%H:%M:%S")
            tous[jeu_id] = payload_save
    else:
        tous.pop(jeu_id, None)
    mb.sauver_json_local(FICHIER_JEUX_JOUES, tous)
    _sync_gh(FICHIER_JEUX_JOUES, "jeux_joues_buteur.json", "update jeux joues")

def get_gemini_client(key: str):
    k = (key or "").strip()
    if not k:
        return None
    proxy = (os.environ.get("GEMINI_PROXY_URL") or "").strip()
    base_url = (os.environ.get("GEMINI_BASE_URL") or "").strip()
    if proxy or base_url:
        try:
            from google.genai import types
            client_args = {}
            if base_url:
                client_args["base_url"] = base_url
            if proxy:
                client_args["client_args"] = {"proxy": proxy}
            http_opts = types.HttpOptions(**client_args) if client_args else None
            return genai.Client(api_key=k, http_options=http_opts) if http_opts else genai.Client(api_key=k)
        except Exception:
            pass
    return genai.Client(api_key=k)

def extraire_json_propre(texte: str) -> dict:
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", texte, re.DOTALL)
    brut = m.group(1) if m else texte
    d, f = brut.find("{"), brut.rfind("}")
    if d != -1 and f != -1:
        brut = brut[d:f + 1]
    return json.loads(brut)

def parse_dt_match(date_str: str, heure_str: str):
    m_h = re.search(r"(\d{1,2})\s*[:hH]\s*(\d{2})", str(heure_str or ""))
    if not m_h:
        return None
    try:
        dt_d = datetime.strptime(str(date_str).strip(), "%d/%m/%Y")
        return dt_d.replace(hour=int(m_h.group(1)), minute=int(m_h.group(2)), second=0)
    except Exception:
        return None

def determiner_vague_horaire(heure_str: str) -> tuple[str, str]:
    m = re.search(r"(\d{1,2})\s*[:hH]\s*(\d{2})", str(heure_str or ""))
    if not m:
        return "V_AUTRE", "Autres horaires"
    mins = int(m.group(1)) * 60 + int(m.group(2))
    if mins < 15 * 60:
        return "V1_MATIN", "🌅 Vague 1 (Avant 15h00)"
    if mins <= 18 * 60 + 15:
        return "V2_APREM", "☀️ Vague 2 (15h00 – 18h15)"
    if mins <= 20 * 60 + 15:
        return "V3_SOIREE", "🌆 Vague 3 (18h30 – 20h15)"
    return "V4_PRIME", "🌙 Vague 4 (20h30 – 23h59)"

def detecter_vague_actuelle_auto(vagues_dispo: list) -> str:
    now_hm = maintenant_fr().strftime("%H:%M")
    _, lbl_now = determiner_vague_horaire(now_hm)
    if lbl_now in vagues_dispo:
        return lbl_now
    for v in vagues_dispo:
        if v != "Toutes les vagues":
            return v
    return "Toutes les vagues"

def determiner_statut_match_auto(date_str: str, heure_str: str, live_info: dict = None) -> tuple[str, str]:
    if live_info:
        min_l = int(live_info.get("minute", 0))
        if live_info.get("termine") or (min_l >= 90 and any(k in str(live_info.get("faits_match", "")).lower() for k in ("terminé", "fin", "ft", "final"))):
            return "TERMINE", "🏁 Terminé"
        if min_l > 0:
            return "EN_COURS", f"🔴 Direct ({min_l}')"
    dt_ko = parse_dt_match(date_str, heure_str)
    if not dt_ko:
        return "A_VENIR", "⏳ À venir"
    diff = (maintenant_fr() - dt_ko).total_seconds() / 60.0
    if diff < -75:
        return "A_VENIR", "⏳ À venir"
    if -75 <= diff < 0:
        return "H60", "🟢 Fenêtre H-60"
    if 0 <= diff <= 145:
        return "EN_COURS", f"🔴 Direct (~{min(90, int(diff))}')"
    return "TERMINE", "🏁 Terminé"

def calculer_score_passeur(score_decisif: float, creativite_xa: float) -> float:
    return round(min(99.5, max(0.0, float(score_decisif) * 0.62 + float(creativite_xa) * 3.85)), 1)

def calculer_cote_passeur_anj(cote_buteur: float, creativite_xa: float) -> float:
    cb = max(1.15, float(cote_buteur or 2.50))
    ratio = 1.48 if creativite_xa >= 8.8 else (1.62 if creativite_xa >= 8.0 else 1.78)
    return round(min(18.0, max(1.85, cb * ratio)), 2)

def evaluer_value_cote(score: float, cote_reelle: float, est_decisif: bool = False) -> dict:
    sc = max(1.0, min(99.5, float(score)))
    if est_decisif:
        p = max(0.08, min(0.84, 0.24 + (sc - 70.0) * 0.0145))
    else:
        p = max(0.06, min(0.76, 0.18 + (sc - 70.0) * 0.0125))
    cote_juste = round(1.0 / p, 2)
    cote_min_value = round(cote_juste * 1.05, 2)
    if not cote_reelle or cote_reelle <= 1.01:
        return {"p_estimee": round(p * 100, 1), "cote_juste": cote_juste, "cote_min_value": cote_min_value, "edge_pct": 0.0, "statut_value": "Cote non saisie"}
    edge = round(((p * float(cote_reelle)) - 1.0) * 100.0, 1)
    if edge >= 8.0:
        st_v = f"💎 GROSSE VALUE (+{edge}%)"
    elif edge >= 0.0:
        st_v = f"✅ VALUE OK (+{edge}%)"
    else:
        st_v = f"⚠️ COTE TROP BASSE ({edge}%)"
    return {"p_estimee": round(p * 100, 1), "cote_juste": cote_juste, "cote_min_value": cote_min_value, "edge_pct": edge, "statut_value": st_v}

def _lire_cotes_joueur(entree: dict) -> tuple[float, float, float]:
    if not isinstance(entree, dict):
        return 0.0, 0.0, 0.0
    return float(entree.get("buteur") or 0.0), float(entree.get("decisif") or 0.0), float(entree.get("passeur") or 0.0)

def _badge_horaire_ticket(ticket: dict) -> str:
    ko_h = str(ticket.get("premier_ko_heure") or "--:--").strip()
    ko_dt = ticket.get("premier_ko_dt")
    if isinstance(ko_dt, datetime) and ko_dt <= maintenant_fr():
        return f'<span class="ko-badge-live">🔴 EN COURS ({_esc(ko_h)})</span>'
    return f'<span class="ko-badge-av">🕒 À jouer avant {_esc(ko_h)}</span>'

def _evaluer_statut_live_leg(leg: dict, live_jour_dict: dict) -> tuple[str, str]:
    cle_m = f"{leg['date']}|{leg['match']}"
    lv = live_jour_dict.get(cle_m)
    if not lv:
        return "A_VENIR", ""

    m_type = leg.get("marche_type", "BUTEUR")
    j_norm = mb.norm_txt(leg.get("joueur", ""))
    min_l = int(lv.get("minute", 0))
    est_fini = bool(lv.get("termine")) or (min_l >= 90 and any(k in str(lv.get("faits_match", "")).lower() for k in ("terminé", "fin", "ft", "final")))

    for jl in lv.get("classement_live", []):
        jl_n = mb.norm_txt(jl.get("Joueur", ""))
        if j_norm and (j_norm in jl_n or jl_n in j_norm):
            buts = int(jl.get("Buts Live", 0))
            passes = int(jl.get("Passes D Live", 0))
            if m_type == "BUTEUR" and buts >= 1:
                return "GAGNE", f'<span class="leg-hit-badge">🏆 A MARQUÉ ({buts}⚽) • VALIDÉ</span>'
            if m_type == "PASSEUR" and passes >= 1:
                return "GAGNE", f'<span class="leg-hit-badge">🏆 PASSE D ({passes}🅰️) • VALIDÉ</span>'
            if m_type == "DECISIF" and (buts >= 1 or passes >= 1):
                detail_dp = f"{buts}⚽" if buts >= 1 else f"{passes}🅰️"
                return "GAGNE", f'<span class="leg-hit-badge">🏆 DÉCISIF ({detail_dp}) • VALIDÉ</span>'
            if est_fini:
                return "PERDU", '<span class="leg-miss-badge">❌ NON VALIDÉ (FT)</span>'
            if min_l > 0:
                return "EN_COURS", f'<span class="leg-live-badge">🔴 En cours ({min_l}\')</span>'
    return "A_VENIR", ""

def _evaluer_statut_global_jeu(jeu: dict, live_jour_dict: dict) -> tuple[str, int, int]:
    legs = jeu.get("legs") or []
    if not legs:
        return "EN_COURS", 0, 0
    nb_g, nb_p = 0, 0
    for lg in legs:
        st_c, _ = _evaluer_statut_live_leg(lg, live_jour_dict)
        if st_c == "GAGNE":
            nb_g += 1
        elif st_c == "PERDU":
            nb_p += 1
    if nb_p > 0:
        return "PERDANT", nb_g, len(legs)
    if nb_g == len(legs):
        return "GAGNANT", nb_g, len(legs)
    return "EN_COURS", nb_g, len(legs)

def _render_legs_html_ticket(legs: list, badge_bg: str, live_jour_dict: dict) -> tuple[str, int, bool]:
    legs_html = ""
    nb_gagnes_tk = 0
    a_un_perdu_tk = False

    for lg in legs:
        m_t = lg.get("marche_type", "BUTEUR")
        if m_t == "PASSEUR":
            pill_mkt = '<span class="mkt-pill-passeur">🅰️ PASSEUR</span>'
        elif m_t == "DECISIF":
            pill_mkt = '<span class="mkt-pill-decisif">⚡ DÉCISIF</span>'
        else:
            pill_mkt = '<span class="mkt-pill-buteur">🎯 BUTEUR</span>'

        st_leg_code, st_leg_badge = _evaluer_statut_live_leg(lg, live_jour_dict)
        leg_cls = "combi-leg"
        if st_leg_code == "GAGNE":
            leg_cls += " combi-leg-won"
            nb_gagnes_tk += 1
        elif st_leg_code == "PERDU":
            leg_cls += " combi-leg-lost"
            a_un_perdu_tk = True

        h_lg = f" • {lg['heure']}" if lg.get("heure") else ""
        b_over = '<span class="over-badge">🔥 OVER</span>' if lg.get("match_over") else ""
        b_pen = '<span class="pen-badge">PEN</span>' if lg.get("pen_taker") else ('<span class="pen-badge">CPA</span>' if lg.get("cpa_taker") else "")
        b_compo = '<span class="pen-badge">H-60 OK</span>' if lg.get("compo_ok") else ""

        legs_html += (
            f'<div class="{leg_cls}"><div>{pill_mkt}<strong>{_esc(lg["joueur"])}</strong> ({_esc(lg["match"])}{_esc(h_lg)}){b_over}{b_pen}{b_compo}{st_leg_badge}<br>'
            f'<span style="color:#94a3b8;font-size:0.78rem;">Score {lg["score"]}/100 • EV {lg.get("edge_pct", 0):+.1f}%</span></div>'
            f'<div style="font-weight:900;color:{badge_bg};font-size:1.05rem;">{lg["cote"]:.2f}</div></div>'
        )
    return legs_html, nb_gagnes_tk, a_un_perdu_tk

def _serialiser_legs_pour_jeu(legs: list) -> list:
    out = []
    for lg in legs:
        out.append({
            "cle": lg.get("cle", ""),
            "marche_type": lg.get("marche_type", "BUTEUR"),
            "date": lg.get("date", ""),
            "heure": lg.get("heure", ""),
            "match": lg.get("match", ""),
            "joueur": lg.get("joueur", ""),
            "equipe": lg.get("equipe", ""),
            "compo_ok": bool(lg.get("compo_ok", False)),
            "score": float(lg.get("score", 0.0)),
            "cote": float(lg.get("cote", 1.0)),
            "edge_pct": float(lg.get("edge_pct", 0.0)),
            "match_over": bool(lg.get("match_over", False)),
            "pen_taker": bool(lg.get("pen_taker", False)),
            "cpa_taker": bool(lg.get("cpa_taker", False)),
        })
    return out

def jouer_sonnerie_alerte_pc():
    components.html(
        """
        <script>
        (function() {
            const w = window.parent || window;
            if (typeof w._bqPlayAlarm === "function") {
                w._bqPlayAlarm();
            }
        })();
        </script>
        """,
        height=0,
    )

def executer_audit_ia_match(client, modele: str, match_nom: str, competition: str, date_str: str, heure_str: str, forcer_h60: bool = False) -> dict:
    prompt = f"""
Agis comme un analyste quantitatif senior spécialisé dans la prédiction de buteurs et passeurs décisifs au football.
Recherche sur le web les données réelles à jour (cotes françaises ANJ / Winamax / Betclic / Unibet) pour :
- Match : {match_nom} ({competition}) — Date : {date_str} à {heure_str}
- Mode : {"H-60 COMPOSITIONS OFFICIELLES" if forcer_h60 else "PRÉ-MATCH"}

Analyse les 8 à 10 joueurs offensifs majeurs des deux équipes. Vérifie impérativement les blessés, suspendus et compositions probables ou officielles.
Renseigne également le contexte du match :
- "match_ouvert_over": true si match à fort potentiel de buts (Over 2,5 / 3,5 attendu, défenses perméables, rythme élevé)
- "match_ferme_under": true si match fermé/tactique à faible score attendu (Under 2,5)
- "domicile_favori": true si l'équipe à domicile est nettement favorite à marquer plusieurs buts

Réponds UNIQUEMENT en JSON strict :
{{
  "compos_officielles_trouvees": {str(forcer_h60).lower()},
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
    data = extraire_json_propre(resp.text)
    compos_ok = bool(data.get("compos_officielles_trouvees", forcer_h60))
    ctx = data.get("contexte_match") or {}
    joueurs_bruts = data.get("joueurs") or []

    res_calc = mb.analyser_match_buteurs(
        match_nom=match_nom, competition=competition, date_match=date_str,
        joueurs_bruts=joueurs_bruts, contexte_match=ctx, mode_h60=compos_ok,
    )
    res_calc["source_compo"] = data.get("source_compo", "")
    res_calc["heure"] = heure_str

    cotes_auto = {}
    for jb in joueurs_bruts:
        nom_j = str(jb.get("nom", "")).strip()
        cb = float(jb.get("cote_winamax") or 0.0)
        cd = float(jb.get("cote_decisif") or 0.0)
        cp = float(jb.get("cote_passeur") or 0.0)
        if nom_j and (cb >= 1.15 or cd >= 1.13 or cp >= 1.50):
            cotes_auto[f"{date_str}|{match_nom}|{nom_j}"] = {"buteur": cb, "decisif": cd, "passeur": cp}
    if cotes_auto:
        sauvegarder_cotes_combis(cotes_auto)

    return {
        "match": match_nom, "competition": competition, "date": date_str, "heure": heure_str,
        "joueurs_bruts": joueurs_bruts, "contexte_match": ctx, "resultat": res_calc,
        "maj": maintenant_fr().strftime("%H:%M"),
    }

def verifier_compos_web_gemini(client, modele: str, match_nom: str, competition: str, date_str: str, heure_str: str) -> dict:
    prompt = f"""
Recherche sur le web la COMPOSITION OFFICIELLE (Starting XI) publiée pour le match :
{match_nom} ({competition}) le {date_str} à {heure_str}.
Si les 11 titulaires officiels ne sont pas encore annoncés, réponds "compos_publiees": false.
Réponds UNIQUEMENT en JSON strict :
{{
  "compos_publiees": true,
  "source": "ESPN / UEFA / Club",
  "titulaires": ["Nom 1", "Nom 2"],
  "remplacants": ["Nom R1"],
  "absents": ["Nom A1"]
}}
"""
    resp = client.models.generate_content(
        model=modele,
        contents=prompt,
        config=types.GenerateContentConfig(tools=[types.Tool(google_search=types.GoogleSearch())], temperature=0.0, seed=42),
    )
    return extraire_json_propre(resp.text)

def recalculer_live_complet(val_analyse: dict, live_existant: dict | None, odds_api_key: str = "") -> dict:
    """Version corrigée (Mission 8) : calcul complet même avant les premières stats individuelles ESPN."""
    res_pm = val_analyse.get("resultat", {})
    joueurs_pm = res_pm.get("classement_complet", [])
    ctx_m = val_analyse.get("contexte_match") or {}
    est_over = bool(ctx_m.get("match_ouvert_over", False))
    bruts_map = {str(x.get("nom", "")).lower().strip(): x for x in val_analyse.get("joueurs_bruts", [])}
    cotes_mem = charger_cotes_combis()

    m_cur = int((live_existant or {}).get("minute", 0))
    sd = int((live_existant or {}).get("score_dom", 0))
    se = int((live_existant or {}).get("score_ext", 0))
    faits = str((live_existant or {}).get("faits_match", ""))
    est_termine = bool((live_existant or {}).get("termine", False))
    ts_termine = float((live_existant or {}).get("ts_termine") or 0.0)
    buteurs_liste = list((live_existant or {}).get("buteurs_live_liste") or [])

    try:
        dt_m = datetime.strptime(str(val_analyse["date"]).strip(), "%d/%m/%Y").date()
        espn_data = mb.recuperer_compos_espn_auto(
            val_analyse["match"], dt_m, competition_hint=val_analyse.get("competition", "")
        )
    except Exception:
        espn_data = None

    if espn_data and espn_data.get("live_events"):
        if espn_data.get("minute_live"):
            m_cur = int(espn_data["minute_live"])
        if espn_data.get("score_dom") is not None:
            sd = int(espn_data["score_dom"])
        if espn_data.get("score_ext") is not None:
            se = int(espn_data["score_ext"])
        if espn_data.get("faits_match"):
            faits = str(espn_data["faits_match"])
        if espn_data.get("termine"):
            est_termine = True
            if ts_termine == 0.0:
                ts_termine = time.time()
        if espn_data.get("buteurs_live_liste"):
            buteurs_liste = espn_data["buteurs_live_liste"]

    cotes_odds_live = _recuperer_cotes_live_odds_api(val_analyse["match"], odds_api_key)
    prev_map = {j["Joueur"]: j for j in (live_existant or {}).get("classement_live", [])}
    stats_espn = (espn_data or {}).get("stats_joueurs_live") or {}
    now_ts = time.time()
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
        cle_j = f"{val_analyse['date']}|{val_analyse['match']}|{nom}"
        cb_pm, _, _ = _lire_cotes_joueur(cotes_mem.get(cle_j) or {})
        cb_pm = cb_pm or float(j.get("Cote Buteur") or 2.40)

        cote_reelle_api = 0.0
        for k_o, v_o in cotes_odds_live.items():
            if mb.meme_joueur(nom, k_o):
                cote_reelle_api = v_o
                break
        cote_live = round(cote_reelle_api, 2) if cote_reelle_api > 1.1 else round(max(1.35, cb_pm * (1.0 + max(0, m_cur - 15) * 0.011)), 2)

        row_j = {
            "Joueur": nom, "Équipe": j["Équipe"], "Score Pré-Match": sc_base, "Score Live": sc_live,
            "Évolution": round(sc_live - sc_base, 1), "Créativité xA": crea_xa,
            "Cote Buteur": cb_pm, "Cote Buteur Live": cote_live,
            "Tirs Cadrés": tirs_cad, "Tirs Totaux": tirs_tot, "Delta Tirs 10m": delta_10m,
            "Ts Dernier Tir": ts_dernier_tir,
            "Buts Live": buts_l, "Passes D Live": passes_l, "Cartons Jaunes": cj_l,
            "Remplacé": remplace_l,
            "Match Ouvert": est_over, "Penalty Taker": pen_taker,
            "Contexte": j.get("Contexte", ""),
        }
        tier_r, _, m_cons = mb.evaluer_2_radars_live(row_j, m_cur, sd, se, faits, val_analyse["match"])
        row_j["Conseil Live"] = "🔄 Remplacé" if remplace_l else (f"[{tier_r}] {m_cons}" if tier_r else "⏸ Observation")
        live_rows.append(row_j)

    live_rows.sort(key=lambda x: x["Score Live"], reverse=True)
    return {
        "match": val_analyse["match"], "competition": val_analyse["competition"],
        "date": val_analyse["date"], "heure": val_analyse.get("heure", ""),
        "minute": m_cur, "score_dom": sd, "score_ext": se, "faits_match": faits,
        "buteurs_live_liste": buteurs_liste,
        "termine": est_termine,
        "ts_termine": ts_termine,
        "classement_live": live_rows, "maj_live": maintenant_fr().strftime("%H:%M:%S"),
    }

def collecter_pool_mixte_combis(analyses_jour_dict: dict, seuil_min: float = 75.0, vague_filtre: str = None, compos_h60_uniquement: bool = True) -> tuple[list, list]:
    cotes_mem = charger_cotes_combis()
    joueurs_u, opts_legs = [], []
    maintenant = maintenant_fr()
    for v_a in analyses_jour_dict.values():
        res = v_a.get("resultat", {})
        est_h60 = bool(res.get("mode_h60", False))
        if compos_h60_uniquement and not est_h60:
            continue
        _, vague_lbl = determiner_vague_horaire(v_a.get("heure", ""))
        if vague_filtre and vague_filtre != "Toutes les vagues" and vague_lbl != vague_filtre:
            continue
        dt_ko = parse_dt_match(v_a.get("date", ""), v_a.get("heure", ""))
        deja_dem = bool(dt_ko and dt_ko <= maintenant)

        ctx_m = v_a.get("contexte_match") or {}
        est_match_over = bool(ctx_m.get("match_ouvert_over", False))
        est_match_under = bool(ctx_m.get("match_ferme_under", False))
        if est_match_under:
            continue

        bruts_map = {str(x.get("nom", "")).lower().strip(): x for x in v_a.get("joueurs_bruts", [])}
        for j in res.get("classement_complet", []):
            st_c = str(j.get("Statut Compo", "")).upper()
            if est_h60 and any(k in st_c for k in ("BANC", "ABSENT", "FORFAIT", "SUSPENDU", "BLESS")):
                continue
            if float(j.get("Couverture %", 100.0)) < 60.0:
                continue

            jb = bruts_map.get(str(j["Joueur"]).lower().strip(), {})
            notes_j = jb.get("notes") or {}
            flags_j = jb.get("flags") or {}

            min_att = float(notes_j.get("minutes_attendues") or 8.0)
            if min_att < 7.5:
                continue

            tirs_surf = float(notes_j.get("tirs_surface") or 7.5)
            xg_90 = float(notes_j.get("xg_90") or 7.5)
            crea_xa = float(notes_j.get("creativite_xa") or 6.5)
            passes_cles = float(notes_j.get("passes_cles") or 7.0)

            pen_taker = bool(flags_j.get("penalty_taker", False))
            cpa_taker = bool(flags_j.get("cpa_taker", False))
            dom_fav = bool(flags_j.get("domicile_favori", ctx_m.get("domicile_favori", False)))

            sc_b = float(j.get("Score Buteur", 0.0))
            sc_d = float(j.get("Score Décisif", 0.0))
            sc_p = calculer_score_passeur(sc_d, crea_xa)

            bonus_tri_b = (2.5 if est_match_over else 0.0) + (1.2 if dom_fav else 0.0) + (1.5 if pen_taker else 0.0)
            bonus_tri_p = (2.5 if est_match_over else 0.0) + (1.2 if dom_fav else 0.0) + (1.4 if cpa_taker else 0.0)
            bonus_tri_d = (2.5 if est_match_over else 0.0) + (1.2 if dom_fav else 0.0) + (1.2 if (pen_taker or cpa_taker) else 0.0)

            if max(sc_b, sc_d, sc_p) < seuil_min:
                continue

            cle_j = f"{v_a['date']}|{v_a['match']}|{j['Joueur']}"
            cb, cd, cp = _lire_cotes_joueur(cotes_mem.get(cle_j) or {})
            if cp < 1.15 and cb >= 1.15:
                cp = calculer_cote_passeur_anj(cb, crea_xa)

            vb = evaluer_value_cote(sc_b, cb, False)
            vd = evaluer_value_cote(sc_d, cd, True)
            vp = evaluer_value_cote(sc_p, cp, False)

            joueurs_u.append({
                "cle": cle_j, "date": v_a["date"], "heure": v_a.get("heure", ""), "vague": vague_lbl,
                "competition": v_a["competition"], "match": v_a["match"], "joueur": j["Joueur"], "equipe": j["Équipe"],
                "compo_ok": est_h60, "deja_demarre": deja_dem, "crea_xa": crea_xa,
                "match_over": est_match_over, "pen_taker": pen_taker, "cpa_taker": cpa_taker, "dom_fav": dom_fav,
                "score_buteur": round(sc_b, 1), "cote_buteur": round(cb, 2),
                "score_passeur": round(sc_p, 1), "cote_passeur": round(cp, 2),
                "score_decisif": round(sc_d, 1), "cote_decisif": round(cd, 2),
            })

            ok_vol_buteur = (tirs_surf >= 7.5 and xg_90 >= 7.5) or pen_taker
            ok_vol_passeur = (crea_xa >= 8.3 and (passes_cles >= 7.5 or cpa_taker))
            ok_vol_decisif = ((xg_90 + crea_xa) / 2.0 >= 7.5) or pen_taker or cpa_taker

            if sc_b >= seuil_min and cb >= 1.15 and ok_vol_buteur and vb["edge_pct"] >= -3.0:
                opts_legs.append({
                    "cle": f"{cle_j}|BUTEUR", "marche_type": "BUTEUR", "date": v_a["date"], "heure": v_a.get("heure", ""),
                    "match": v_a["match"], "joueur": j["Joueur"], "equipe": j["Équipe"],
                    "compo_ok": est_h60, "deja_demarre": deja_dem, "score": round(sc_b, 1),
                    "score_tri": round(sc_b + bonus_tri_b, 1), "cote": round(cb, 2),
                    "p_estimee": vb["p_estimee"], "crea_xa": crea_xa, "edge_pct": vb["edge_pct"],
                    "match_over": est_match_over, "pen_taker": pen_taker, "cpa_taker": cpa_taker,
                })
            if sc_p >= seuil_min and cp >= 1.65 and ok_vol_passeur and sc_b < 82.0 and vp["edge_pct"] >= -3.0:
                opts_legs.append({
                    "cle": f"{cle_j}|PASSEUR", "marche_type": "PASSEUR", "date": v_a["date"], "heure": v_a.get("heure", ""),
                    "match": v_a["match"], "joueur": j["Joueur"], "equipe": j["Équipe"],
                    "compo_ok": est_h60, "deja_demarre": deja_dem, "score": round(sc_p, 1),
                    "score_tri": round(sc_p + bonus_tri_p, 1), "cote": round(cp, 2),
                    "p_estimee": vp["p_estimee"], "crea_xa": crea_xa, "edge_pct": vp["edge_pct"],
                    "match_over": est_match_over, "pen_taker": pen_taker, "cpa_taker": cpa_taker,
                })
            if sc_d >= seuil_min and cd >= 1.13 and ok_vol_decisif and vd["edge_pct"] >= -3.0:
                opts_legs.append({
                    "cle": f"{cle_j}|DECISIF", "marche_type": "DECISIF", "date": v_a["date"], "heure": v_a.get("heure", ""),
                    "match": v_a["match"], "joueur": j["Joueur"], "equipe": j["Équipe"],
                    "compo_ok": est_h60, "deja_demarre": deja_dem, "score": round(sc_d, 1),
                    "score_tri": round(sc_d + bonus_tri_d, 1), "cote": round(cd, 2),
                    "p_estimee": vd["p_estimee"], "crea_xa": crea_xa, "edge_pct": vd["edge_pct"],
                    "match_over": est_match_over, "pen_taker": pen_taker, "cpa_taker": cpa_taker,
                })

    return sorted(joueurs_u, key=lambda x: (x["match_over"], x["dom_fav"], max(x["score_buteur"], x["score_passeur"], x["score_decisif"])), reverse=True), opts_legs

def construire_combis_avant_match(options_legs: list) -> list:
    matchs_av = {o["match"] for o in options_legs if not o.get("deja_demarre")}
    opts_act = [o for o in options_legs if not o.get("deja_demarre")] if len(matchs_av) >= 2 else list(options_legs)

    par_m = {}
    for o in sorted(opts_act, key=lambda x: (x["compo_ok"], x.get("match_over", False), x["score"] >= 80.0, x.get("score_tri", x["score"]), x.get("edge_pct", 0.0)), reverse=True):
        par_m.setdefault(o["match"], [])
        if any(x["joueur"] == o["joueur"] for x in par_m[o["match"]]):
            continue
        if len(par_m[o["match"]]) < 3:
            par_m[o["match"]].append(o)

    matchs_ordonnes = sorted(
        par_m.keys(),
        key=lambda m: (any(x.get("match_over") for x in par_m[m]), max(x.get("score_tri", x["score"]) for x in par_m[m])),
        reverse=True,
    )[:12]

    unites_simples = [[[o] for o in par_m[m]] for m in matchs_ordonnes]
    unites_mixtes = []
    for m in matchs_ordonnes:
        u_m = [[o] for o in par_m[m]]
        if len(par_m[m]) >= 2 and any(x.get("match_over") for x in par_m[m]):
            u_m.append([par_m[m][0], par_m[m][1]])
        unites_mixtes.append(u_m)

    paliers = [
        {"id": "C5",  "titre": "COMBI SÉCURITÉ • COTE > 5",     "seuil": 5.0,  "plafond": 10.0,  "max_k": 3, "strict_1_par_match": True,  "couleur": "#10b981", "badge_bg": "#34d399"},
        {"id": "C10", "titre": "COMBI VALEUR • COTE > 10",      "seuil": 10.0, "plafond": 20.0,  "max_k": 4, "strict_1_par_match": True,  "couleur": "#38bdf8", "badge_bg": "#38bdf8"},
        {"id": "C20", "titre": "COMBI PERFORMANCE • COTE > 20", "seuil": 20.0, "plafond": 50.0,  "max_k": 5, "strict_1_par_match": False, "couleur": "#f59e0b", "badge_bg": "#fbbf24"},
        {"id": "C50", "titre": "COMBI JACKPOT • COTE > 50",     "seuil": 50.0, "plafond": 160.0, "max_k": 7, "strict_1_par_match": False, "couleur": "#8b5cf6", "badge_bg": "#c084fc"},
    ]

    def _generer_pool_combos(pool_u):
        res_c = []
        for nb_m in range(2, min(6, len(pool_u)) + 1):
            for grp in itertools.combinations(pool_u[:10] if nb_m >= 5 else pool_u, nb_m):
                for cmb_unites in itertools.product(*grp):
                    legs_flat = [lg for u in cmb_unites for lg in u]
                    k = len(legs_flat)
                    if k > 7:
                        continue
                    prod = 1.0
                    proba_comb = 1.0
                    for lg in legs_flat:
                        prod *= float(lg["cote"])
                        p_lg = float(lg.get("p_estimee") or max(15.0, min(80.0, lg["score"] - 18.0))) / 100.0
                        proba_comb *= p_lg
                    if prod < 5.0:
                        continue
                    dts = sorted([(parse_dt_match(lg["date"], lg["heure"]), lg["heure"]) for lg in legs_flat if parse_dt_match(lg["date"], lg["heure"])], key=lambda x: x[0])
                    nb_c = sum(1 for lg in legs_flat if lg.get("compo_ok"))
                    nb_over = sum(1 for lg in legs_flat if lg.get("match_over"))
                    ev_moy = round(sum(float(lg.get("edge_pct") or 0.0) for lg in legs_flat) / k, 1)
                    res_c.append({
                        "legs": legs_flat, "k": k, "cote_totale": round(prod, 2),
                        "proba_reussite_pct": round(proba_comb * 100.0, 1),
                        "nb_elite_80": sum(1 for lg in legs_flat if lg["score"] >= 80.0),
                        "nb_compos_ok": nb_c, "toutes_compos_ok": (nb_c == k),
                        "nb_matchs_over": nb_over, "ev_moy": ev_moy,
                        "premier_ko_dt": dts[0][0] if dts else None,
                        "premier_ko_heure": dts[0][1] if dts else (legs_flat[0].get("heure") or "--:--"),
                        "score_moy": round(sum(lg["score"] for lg in legs_flat) / k, 1),
                        "score_min_leg": min(lg["score"] for lg in legs_flat),
                        "sig": frozenset(lg["cle"] for lg in legs_flat),
                    })
        return res_c

    combos_strict = _generer_pool_combos(unites_simples)
    combos_mixtes = _generer_pool_combos(unites_mixtes)

    res_f, pris, joueurs_deja_utilises = [], set(), set()
    for p in paliers:
        src = combos_strict if p["strict_1_par_match"] else combos_mixtes
        cands = [c for c in src if c["cote_totale"] >= p["seuil"] and c["k"] <= p["max_k"] and c["sig"] not in pris] or [c for c in combos_mixtes if c["cote_totale"] >= p["seuil"] and c["sig"] not in pris]
        if not cands:
            res_f.append({"palier": p, "trouve": False, "motif": f"Palier {p['seuil']:.0f}+ en attente des compos officielles H-60."})
            continue
        best = sorted(
            cands,
            key=lambda c: (
                -(1 if p["seuil"] <= c["cote_totale"] < p["plafond"] else 0),
                -int(c["toutes_compos_ok"]),
                sum(1 for lg in c["legs"] if lg["joueur"] in joueurs_deja_utilises),
                -c["nb_matchs_over"],
                -c["ev_moy"],
                -c["score_moy"],
                c["k"],
            ),
        )[0]
        pris.add(best["sig"])
        for lg in best["legs"]:
            joueurs_deja_utilises.add(lg["joueur"])
        res_f.append({"palier": p, "trouve": True, "ticket": best})

    trouves = [x for x in res_f if x.get("trouve")]
    if trouves:
        plus_sur = max(
            trouves,
            key=lambda x: (
                int(x["ticket"]["toutes_compos_ok"]),
                x["ticket"]["proba_reussite_pct"],
                x["ticket"]["score_min_leg"],
                -x["ticket"]["k"],
            ),
        )
        plus_sur["plus_sur"] = True

        meilleur_ev = max(
            trouves,
            key=lambda x: (
                int(x["ticket"]["toutes_compos_ok"]),
                x["ticket"]["nb_matchs_over"],
                (x["ticket"]["ev_moy"] * 1.4) + x["ticket"]["score_moy"] - (x["ticket"]["k"] * 1.3),
            ),
        )
        meilleur_ev["recommande"] = True

    return res_f