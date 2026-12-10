import streamlit as st
import streamlit.components.v1 as components
import requests
import json
import os
import re
import time
import base64
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from google import genai
from google.genai import types

# =====================================================================
# CONFIGURATION DE LA PAGE & STYLE MOBILE DARK
# =====================================================================
st.set_page_config(
    page_title="BUTEUR-QUANT PRO",
    page_icon="⚽",
    layout="wide",
    initial_sidebar_state="collapsed"
)

TZ_PARIS = ZoneInfo("Europe/Paris")

st.markdown("""
<style>
    .stApp { background-color: #0b0f19; color: #f1f5f9; }
    .block-container { padding-top: 1rem; padding-bottom: 3rem; max-width: 960px; }
    .bq-card {
        background: linear-gradient(145deg, #131b2e, #0f1626);
        border: 1px solid #1e293b;
        border-radius: 14px;
        padding: 14px 16px;
        margin-bottom: 12px;
        box-shadow: 0 4px 14px rgba(0,0,0,0.35);
    }
    .bq-card-alert-max {
        background: linear-gradient(145deg, #063729, #0a2922);
        border: 2px solid #10b981;
        border-radius: 14px;
        padding: 14px 16px;
        margin-bottom: 12px;
    }
    .bq-card-alert-mid {
        background: linear-gradient(145deg, #2b2108, #1e1808);
        border: 1px solid #f59e0b;
        border-radius: 14px;
        padding: 14px 16px;
        margin-bottom: 12px;
    }
    .bq-badge-live {
        background: #dc2626; color: white; font-weight: 700;
        padding: 2px 8px; border-radius: 999px; font-size: 0.78rem;
    }
    .bq-badge-comp {
        background: #1d4ed8; color: #dbeafe; font-weight: 600;
        padding: 2px 8px; border-radius: 6px; font-size: 0.75rem;
    }
    .bq-badge-h60 {
        background: #059669; color: white; font-weight: 700;
        padding: 2px 8px; border-radius: 6px; font-size: 0.75rem;
    }
    .bq-player-row {
        background: rgba(15, 23, 42, 0.75);
        border: 1px solid #1e293b;
        border-radius: 10px;
        padding: 10px 12px;
        margin-top: 8px;
    }
    .stButton > button {
        border-radius: 10px;
        font-weight: 600;
        min-height: 44px;
    }
</style>
""", unsafe_allow_html=True)

# =====================================================================
# CONSTANTES, COMPÉTITIONS & FICHIERS DE DONNÉES
# =====================================================================
FICHIER_CONFIG = "config_buteur.json"
FICHIER_MATCHS = "matchs_jour.json"
FICHIER_ANALYSES = "analyses_buteur.json"
FICHIER_LIVE = "live_buteur.json"
FICHIER_BILAN = "bilan_buteur.json"

COMPETITIONS_ESPN = {
    "Ligue des Champions": "uefa.champions",
    "Ligue Europa": "uefa.europa",
    "Conference League": "uefa.europa.conf",
    "Ligue 1": "fra.1",
    "Premier League": "eng.1",
    "La Liga": "esp.1",
    "Serie A": "ita.1",
    "Bundesliga": "ger.1",
    "Eredivisie": "ned.1",
    "Liga Portugal": "por.1",
    "Pro League": "bel.1",
}

GROUPE_EUROPE = ["Ligue des Champions", "Ligue Europa", "Conference League"]
GROUPE_TOP_C1 = ["Ligue des Champions", "Ligue 1", "Premier League", "La Liga", "Serie A", "Bundesliga"]

MODELES_DISPO = [
    "gemini-3.5-flash-lite",
    "gemini-3.8-flash",
    "gemini-2.5-flash",
]

# =====================================================================
# UTILITAIRES JSON & SYNCHRONISATION GITHUB
# =====================================================================
def lire_json(chemin, defaut):
    if os.path.exists(chemin):
        try:
            with open(chemin, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return defaut

def ecrire_json_local(chemin, data):
    try:
        with open(chemin, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except Exception:
        pass

def get_secret(cle, defaut=""):
    try:
        if cle in st.secrets:
            return str(st.secrets[cle]).strip()
    except Exception:
        pass
    return os.environ.get(cle, defaut).strip()

def charger_config():
    cfg_defaut = {
        "api_key": get_secret("GEMINI_API_KEY", ""),
        "odds_api_key": get_secret("ODDS_API_KEY", ""),
        "ntfy_topic": get_secret("NTFY_TOPIC", "buteur_quant_didier_2026"),
        "github_token": get_secret("GITHUB_TOKEN", ""),
        "github_repo": get_secret("GITHUB_REPO", "didiermusy/buteur-quant"),
        "modele_ia": "gemini-3.5-flash-lite",
        "ligues_actives": list(COMPETITIONS_ESPN.keys()),
        "pilote_auto": True,
        "filtre_ultra_ouvert": True,
        "seuil_over_25": 1.75,
        "seuil_favori": 1.55,
    }
    sauve = lire_json(FICHIER_CONFIG, {})
    for k, v in cfg_defaut.items():
        if k not in sauve or (k in ["api_key", "odds_api_key", "github_token"] and not sauve[k]):
            sauve[k] = v
    if sauve.get("modele_ia") not in MODELES_DISPO:
        sauve["modele_ia"] = "gemini-3.5-flash-lite"
    return sauve

def pousser_fichier_github(chemin_fichier, contenu_obj, cfg, message_commit="Auto-update Buteur-Quant"):
    ecrire_json_local(chemin_fichier, contenu_obj)
    token = cfg.get("github_token", "").strip()
    repo = cfg.get("github_repo", "").strip()
    if not token or not repo or "/" not in repo:
        return False
    url = f"https://api.github.com/repos/{repo}/contents/{chemin_fichier}"
    headers = {
        "Authorization": f"token {token}",
        "Accept": "application/vnd.github.v3+json"
    }
    try:
        r_get = requests.get(url, headers=headers, timeout=8)
        sha = r_get.json().get("sha") if r_get.status_code == 200 else None
        contenu_str = json.dumps(contenu_obj, ensure_ascii=False, indent=2)
        payload = {
            "message": message_commit,
            "content": base64.b64encode(contenu_str.encode("utf-8")).decode("utf-8"),
        }
        if sha:
            payload["sha"] = sha
        r_put = requests.put(url, headers=headers, json=payload, timeout=10)
        return r_put.status_code in (200, 201)
    except Exception:
        return False

def envoyer_push_ntfy(titre, message, topic, priorite="high"):
    if not topic:
        return False
    try:
        requests.post(
            f"https://ntfy.sh/{topic.strip()}",
            data=message.encode("utf-8"),
            headers={
                "Title": titre.encode("latin-1", "ignore").decode("latin-1"),
                "Priority": priorite,
                "Tags": "soccer,rotating_light"
            },
            timeout=6
        )
        return True
    except Exception:
        return False

def jouer_son_alerte():
    components.html("""
    <script>
    try {
        const ctx = new (window.AudioContext || window.webkitAudioContext)();
        const osc = ctx.createOscillator();
        const gain = ctx.createGain();
        osc.type = 'triangle';
        osc.frequency.setValueAtTime(880, ctx.currentTime);
        osc.frequency.setValueAtTime(1174.66, ctx.currentTime + 0.15);
        gain.gain.setValueAtTime(0.25, ctx.currentTime);
        gain.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + 0.45);
        osc.connect(gain);
        gain.connect(ctx.destination);
        osc.start();
        osc.stop(ctx.currentTime + 0.45);
    } catch(e) {}
    </script>
    """, height=0)

# =====================================================================
# PRÉ-FILTRE GRATUIT ESPN « MATCHS ULTRA-OUVERTS » (0 €)
# =====================================================================
def _us_vers_dec(ml):
    """Convertit une cote américaine ESPN (+150 / -200) en cote décimale."""
    try:
        v = float(ml)
        if v == 0:
            return None
        return round(1 + (v / 100.0), 2) if v > 0 else round(1 + (100.0 / abs(v)), 2)
    except Exception:
        return None

def est_match_ultra_ouvert(comp_espn, cfg):
    """
    Filtre gratuit avant tout appel IA :
    Conserve uniquement les matchs très ouverts (Over/Under >= 2.75, Over 2.5 <= seuil,
    ou gros favori <= seuil) afin d'économiser 55% à 65% des crédits Gemini.
    """
    if not cfg.get("filtre_ultra_ouvert", True):
        return True, "Filtre désactivé"

    odds_list = comp_espn.get("odds") or []
    if not odds_list:
        return True, "Cotes non publiées (conservé)"

    o = odds_list[0]
    ou_line = o.get("overUnder")
    over_dec = _us_vers_dec(o.get("overOdds"))
    home_dec = _us_vers_dec((o.get("homeTeamOdds") or {}).get("moneyLine"))
    away_dec = _us_vers_dec((o.get("awayTeamOdds") or {}).get("moneyLine"))

    seuil_over = float(cfg.get("seuil_over_25", 1.75))
    seuil_fav = float(cfg.get("seuil_favori", 1.55))

    if ou_line is not None and float(ou_line) >= 2.75:
        return True, f"Ligne O/U {ou_line}"

    if ou_line is not None and float(ou_line) == 2.5 and over_dec is not None and over_dec <= seuil_over:
        return True, f"Over 2.5 @{over_dec}"

    if home_dec is not None and home_dec <= seuil_fav:
        return True, f"Favori Dom @{home_dec}"

    if away_dec is not None and away_dec <= seuil_fav:
        return True, f"Favori Ext @{away_dec}"

    if ou_line is None and home_dec is None and away_dec is None:
        return True, "Cotes absentes"

    return False, f"Fermé (O/U {ou_line}, Over @{over_dec}, 1/2 @{home_dec}/{away_dec})"

# =====================================================================
# RÉCUPÉRATION DU PROGRAMME ESPN & COMPOSITIONS H-60 (0 €)
# =====================================================================
def recuperer_programme_espn(cfg, date_str=None):
    if not date_str:
        date_str = datetime.now(TZ_PARIS).strftime("%Y%m%d")

    ligues_choisies = cfg.get("ligues_actives", list(COMPETITIONS_ESPN.keys()))
    matchs_trouves = []
    matchs_filtres_fermes = 0

    for nom_ligue in ligues_choisies:
        slug = COMPETITIONS_ESPN.get(nom_ligue)
        if not slug:
            continue
        url = f"https://site.api.espn.com/apis/site/v2/sports/soccer/{slug}/scoreboard?dates={date_str}"
        try:
            r = requests.get(url, timeout=8)
            if r.status_code != 200:
                continue
            data = r.json()
            for ev in data.get("events", []):
                comp = (ev.get("competitions") or [{}])[0]
                ouvert, raison_filtre = est_match_ultra_ouvert(comp, cfg)
                if not ouvert:
                    matchs_filtres_fermes += 1
                    continue

                competitors = comp.get("competitors", [])
                if len(competitors) < 2:
                    continue
                home = next((c for c in competitors if c.get("homeAway") == "home"), competitors[0])
                away = next((c for c in competitors if c.get("homeAway") == "away"), competitors[1])

                nom_dom = home.get("team", {}).get("displayName", "Domicile")
                nom_ext = away.get("team", {}).get("displayName", "Extérieur")
                affiche = f"{nom_dom} - {nom_ext}"

                date_iso = ev.get("date", "")
                try:
                    dt_utc = datetime.fromisoformat(date_iso.replace("Z", "+00:00"))
                    dt_fr = dt_utc.astimezone(TZ_PARIS)
                    heure_str = dt_fr.strftime("%H:%M")
                    ts_kickoff = dt_fr.timestamp()
                except Exception:
                    heure_str = "20:00"
                    ts_kickoff = 0

                status_obj = comp.get("status", {}).get("type", {})
                etat = status_obj.get("state", "pre")

                matchs_trouves.append({
                    "id_espn": str(ev.get("id", "")),
                    "slug_espn": slug,
                    "competition": nom_ligue,
                    "affiche": affiche,
                    "domicile": nom_dom,
                    "exterieur": nom_ext,
                    "heure": heure_str,
                    "ts_kickoff": ts_kickoff,
                    "etat": etat,
                    "tag_ouverture": raison_filtre,
                    "date_jour": date_str
                })
        except Exception:
            continue

    matchs_trouves.sort(key=lambda x: (x.get("heure", "99:99"), x.get("competition", ""), x.get("affiche", "")))
    return matchs_trouves, matchs_filtres_fermes

def verifier_compos_h60(matchs_jour, analyses, cfg):
    """Vérifie gratuitement sur ESPN les 11 titulaires officiels à H-60."""
    now_ts = datetime.now(TZ_PARIS).timestamp()
    maj_effectuee = False

    for m in matchs_jour:
        affiche = m["affiche"]
        if affiche not in analyses:
            continue
        ana = analyses[affiche]
        if ana.get("h60_verrouille"):
            continue

        ts_ko = m.get("ts_kickoff", 0)
        # Fenêtre H-70 à H+15
        if ts_ko > 0 and not (ts_ko - 4200 <= now_ts <= ts_ko + 900):
            continue

        id_espn = m.get("id_espn")
        slug = m.get("slug_espn")
        if not id_espn or not slug:
            continue

        url = f"https://site.api.espn.com/apis/site/v2/sports/soccer/{slug}/summary?event={id_espn}"
        try:
            r = requests.get(url, timeout=8)
            if r.status_code != 200:
                continue
            data = r.json()
            rosters = data.get("rosters", [])
            titulaires = set()
            for r_team in rosters:
                for p in r_team.get("roster", []):
                    if p.get("starter"):
                        nom_p = p.get("athlete", {}).get("displayName", "").lower().strip()
                        if nom_p:
                            titulaires.add(nom_p)

            if len(titulaires) >= 18:
                joueurs_ana = ana.get("joueurs", [])
                for j in joueurs_ana:
                    nom_j = j.get("nom", "").lower().strip()
                    nom_famille = nom_j.split()[-1] if nom_j else ""
                    est_titu = any(nom_j in t or (len(nom_famille) >= 4 and nom_famille in t) for t in titulaires)
                    j["titulaire_h60"] = est_titu
                    if est_titu:
                        j["proba"] = min(98.0, round(float(j.get("proba", 75)) + 3.5, 1))
                    else:
                        j["proba"] = max(40.0, round(float(j.get("proba", 75)) - 15.0, 1))

                ana["h60_verrouille"] = True
                ana["h60_heure"] = datetime.now(TZ_PARIS).strftime("%H:%M")
                analyses[affiche] = ana
                maj_effectuee = True
        except Exception:
            continue

    if maj_effectuee:
        pousser_fichier_github(FICHIER_ANALYSES, analyses, cfg, "Sync compos H-60")
    return analyses, maj_effectuee

# =====================================================================
# AUDIT IA GEMINI (MATCHS OUVERTS UNIQUEMENT)
# =====================================================================
def auditer_match_gemini(match_info, cfg):
    api_key = cfg.get("api_key", "").strip()
    if not api_key:
        raise ValueError("Clé API Gemini manquante dans la configuration.")

    client = genai.Client(api_key=api_key)
    modele = cfg.get("modele_ia", "gemini-3.5-flash-lite")

    prompt = f"""Tu es un analyste quantitatif football spécialisé sur les marchés Buteurs et Passeurs décisifs.
Analyse ce match de football :
- Affiche : {match_info['affiche']}
- Compétition : {match_info['competition']}
- Heure (Paris) : {match_info['heure']}
- Signal marché : {match_info.get('tag_ouverture', 'Match ouvert')}

Identifie les 4 joueurs les plus susceptibles de marquer ou d'être décisifs (buteurs attitrés, tireurs de penalties, forme récente, compos probables, cotes buteur réelles).
Réponds EXCLUSIVEMENT en JSON valide suivant strictement cette structure, sans texte autour :
{{
  "profil_match": "match_ouvert_over",
  "xg_estime": 3.1,
  "resume_tactique": "Analyse courte en 2 phrases des forces offensives et failles défensives.",
  "joueurs": [
    {{
      "nom": "Nom Prénom",
      "equipe": "Nom équipe",
      "role": "Buteur / Penalty",
      "proba": 88.5,
      "cote": 2.35,
      "argument": "Justification concise (stats, penalties, forme)."
    }}
  ]
}}"""

    response = client.models.generate_content(
        model=modele,
        contents=prompt,
        config=types.GenerateContentConfig(
            tools=[types.Tool(google_search=types.GoogleSearch())],
            temperature=0.2,
        ),
    )

    texte = (response.text or "").strip()
    match_json = re.search(r"\{.*\}", texte, re.DOTALL)
    if not match_json:
        raise ValueError(f"Réponse IA non JSON : {texte[:160]}")

    resultat = json.loads(match_json.group(0))
    resultat["affiche"] = match_info["affiche"]
    resultat["competition"] = match_info["competition"]
    resultat["heure"] = match_info["heure"]
    resultat["id_espn"] = match_info.get("id_espn", "")
    resultat["slug_espn"] = match_info.get("slug_espn", "")
    resultat["date_audit"] = datetime.now(TZ_PARIS).strftime("%Y-%m-%d %H:%M")
    resultat["h60_verrouille"] = False
    return resultat

# =====================================================================
# SCANNER EN DIRECT ESPN & DÉTECTION RADAR +++ / ++ (0 €)
# =====================================================================
def scanner_direct_espn(matchs_jour, analyses, live_data, cfg):
    now_fr = datetime.now(TZ_PARIS)
    alertes_nouvelles = []
    matchs_live_maj = {}

    # Inclut les matchs du programme en cours + ceux envoyés manuellement en live
    affiches_a_surveiller = {}
    for m in matchs_jour:
        if m.get("etat") == "in" or m["affiche"] in live_data:
            affiches_a_surveiller[m["affiche"]] = m

    for aff, l_info in live_data.items():
        if aff not in affiches_a_surveiller:
            affiches_a_surveiller[aff] = l_info

    for affiche, m in affiches_a_surveiller.items():
        ana = analyses.get(affiche)
        if not ana:
            continue

        id_espn = m.get("id_espn") or ana.get("id_espn")
        slug = m.get("slug_espn") or ana.get("slug_espn")
        score_str = m.get("score", "0 - 0")
        minute_int = int(m.get("minute", 0))
        buteurs_match = m.get("buteurs", [])
        tirs_cadres_map = {}

        if id_espn and slug:
            url = f"https://site.api.espn.com/apis/site/v2/sports/soccer/{slug}/summary?event={id_espn}"
            try:
                r = requests.get(url, timeout=7)
                if r.status_code == 200:
                    data = r.json()
                    header = (data.get("header", {}).get("competitions") or [{}])[0]
                    status_obj = header.get("status", {})
                    etat_espn = status_obj.get("type", {}).get("state", "in")
                    if etat_espn == "post":
                        continue

                    horloge = status_obj.get("displayClock", "0'")
                    m_digits = re.findall(r"\d+", str(horloge))
                    if m_digits:
                        minute_int = int(m_digits[0])

                    comps = header.get("competitors", [])
                    if len(comps) >= 2:
                        h_c = next((c for c in comps if c.get("homeAway") == "home"), comps[0])
                        a_c = next((c for c in comps if c.get("homeAway") == "away"), comps[1])
                        score_str = f"{h_c.get('score', '0')} — {a_c.get('score', '0')}"

                    # Extraction buteurs et tirs cadrés
                    buteurs_match = []
                    for detail in header.get("details", []):
                        if detail.get("scoringPlay"):
                            clk = detail.get("clock", {}).get("displayValue", "")
                            for ath in detail.get("athletesInvolved", []):
                                buteurs_match.append(f"{ath.get('displayName', '')} ({clk})")

                    for r_team in data.get("rosters", []):
                        for p in r_team.get("roster", []):
                            nom_p = p.get("athlete", {}).get("displayName", "").lower()
                            stats_p = {s.get("name"): s.get("value", 0) for s in p.get("stats", [])}
                            sot = int(float(stats_p.get("shotsOnTarget", 0) or 0))
                            if nom_p and sot > 0:
                                tirs_cadres_map[nom_p] = sot
            except Exception:
                pass

        # Calcul des indices live par joueur et déclenchement Radar +++ / ++
        joueurs_live = []
        niveau_alerte_match = 0

        for j in ana.get("joueurs", []):
            nom_j = j.get("nom", "")
            nom_low = nom_j.lower()
            sot_j = 0
            for k_p, v_sot in tirs_cadres_map.items():
                if nom_low in k_p or (len(nom_low.split()[-1]) >= 4 and nom_low.split()[-1] in k_p):
                    sot_j = v_sot
                    break

            a_marque = any(nom_low.split()[-1] in b.lower() for b in buteurs_match if len(nom_low.split()[-1]) >= 4)
            proba_base = float(j.get("proba", 80.0))
            bonus_live = (sot_j * 3.5) + (2.0 if minute_int >= 35 else 0.0)
            score_live = round(min(99.0, proba_base + bonus_live), 1)

            # Règles d'activation Radar +++ (fenêtre >= 35e minute) et ++
            alerte_j = ""
            if minute_int >= 35 and not a_marque:
                if (score_live >= 91.0 and sot_j >= 1) or sot_j >= 2:
                    alerte_j = "+++"
                    niveau_alerte_match = max(niveau_alerte_match, 3)
                elif score_live >= 87.0 and minute_int >= 45:
                    alerte_j = "++"
                    niveau_alerte_match = max(niveau_alerte_match, 2)

            joueurs_live.append({
                "nom": nom_j,
                "equipe": j.get("equipe", ""),
                "proba_base": proba_base,
                "score_live": score_live,
                "delta": round(score_live - proba_base, 1),
                "cote": j.get("cote", 2.0),
                "sot": sot_j,
                "a_marque": a_marque,
                "alerte": alerte_j
            })

            # Envoi Push Android unique par joueur/alerte
            cle_push = f"{affiche}_{nom_j}_{alerte_j}"
            if alerte_j and cle_push not in st.session_state.get("push_envoyes", set()):
                st.session_state.setdefault("push_envoyes", set()).add(cle_push)
                alertes_nouvelles.append(f"RADAR {alerte_j} • {nom_j} ({affiche} - {minute_int}') @{j.get('cote')}")
                envoyer_push_ntfy(
                    f"RADAR {alerte_j} : {nom_j}",
                    f"{affiche} ({score_str} • {minute_int}') | Live {score_live} | @{j.get('cote')}",
                    cfg.get("ntfy_topic", "")
                )

        matchs_live_maj[affiche] = {
            "affiche": affiche,
            "competition": m.get("competition", ana.get("competition", "")),
            "heure": m.get("heure", ana.get("heure", "")),
            "id_espn": id_espn,
            "slug_espn": slug,
            "score": score_str,
            "minute": minute_int,
            "buteurs": buteurs_match,
            "niveau_alerte": niveau_alerte_match,
            "joueurs": joueurs_live,
            "maj_heure": now_fr.strftime("%H:%M:%S")
        }

    ecrire_json_local(FICHIER_LIVE, matchs_live_maj)
    return matchs_live_maj, alertes_nouvelles

# =====================================================================
# INITIALISATION SESSION & BARRE LATÉRALE MOBILE
# =====================================================================
cfg = charger_config()
date_aujourdhui = datetime.now(TZ_PARIS).strftime("%Y%m%d")
date_lisible = datetime.now(TZ_PARIS).strftime("%d/%m/%Y")

if "onglet_actif" not in st.session_state:
    st.session_state["onglet_actif"] = 1
if "erreurs_session" not in st.session_state:
    st.session_state["erreurs_session"] = {}

with st.sidebar:
    st.markdown("### ⚙️ BUTEUR-QUANT PRO")

    # Sélection rapide des championnats
    n_actifs = len(cfg.get("ligues_actives", []))
    st.markdown(f"**🏆 Championnats actifs ({n_actifs}/{len(COMPETITIONS_ESPN)})**")
    c_b1, c_b2, c_b3 = st.columns(3)
    if c_b1.button("✅ Tous", use_container_width=True):
        cfg["ligues_actives"] = list(COMPETITIONS_ESPN.keys())
        pousser_fichier_github(FICHIER_CONFIG, cfg, cfg, "Config: Tous championnats")
        st.rerun()
    if c_b2.button("🇪🇺 Europe", use_container_width=True):
        cfg["ligues_actives"] = GROUPE_EUROPE
        pousser_fichier_github(FICHIER_CONFIG, cfg, cfg, "Config: Europe")
        st.rerun()
    if c_b3.button("🏆 Top+C1", use_container_width=True):
        cfg["ligues_actives"] = GROUPE_TOP_C1
        pousser_fichier_github(FICHIER_CONFIG, cfg, cfg, "Config: Top + C1")
        st.rerun()

    ligues_sel = st.multiselect(
        "Ligues surveillées",
        options=list(COMPETITIONS_ESPN.keys()),
        default=[l for l in cfg.get("ligues_actives", []) if l in COMPETITIONS_ESPN],
        label_visibility="collapsed"
    )

    pilote_auto = st.toggle("🤖 Pilote Auto (Audits + Live)", value=cfg.get("pilote_auto", True))

    with st.expander("🔥 Filtre Matchs Ultra-Ouverts (0 €)", expanded=True):
        filtre_ouvert = st.toggle("N'auditer que les matchs à buts", value=cfg.get("filtre_ultra_ouvert", True))
        seuil_over = st.slider("Cote max Over 2.5", 1.50, 2.00, float(cfg.get("seuil_over_25", 1.75)), 0.05)
        seuil_fav = st.slider("Cote max Gros Favori", 1.30, 1.85, float(cfg.get("seuil_favori", 1.55)), 0.05)

    with st.expander("🔐 Clés API, GitHub & Modèle IA", expanded=False):
        api_key_in = st.text_input("Clé API Gemini", value=cfg.get("api_key", ""), type="password")
        modele_in = st.selectbox(
            "Modèle IA",
            options=MODELES_DISPO,
            index=MODELES_DISPO.index(cfg.get("modele_ia", "gemini-3.5-flash-lite"))
        )
        ntfy_in = st.text_input("Canal Push Android (ntfy)", value=cfg.get("ntfy_topic", ""))
        gh_token_in = st.text_input("GitHub Token", value=cfg.get("github_token", ""), type="password")
        gh_repo_in = st.text_input("Dépôt GitHub", value=cfg.get("github_repo", "didiermusy/buteur-quant"))

    if st.button("💾 Enregistrer ma config", type="primary", use_container_width=True):
        cfg["ligues_actives"] = ligues_sel
        cfg["pilote_auto"] = pilote_auto
        cfg["filtre_ultra_ouvert"] = filtre_ouvert
        cfg["seuil_over_25"] = seuil_over
        cfg["seuil_favori"] = seuil_fav
        if api_key_in.strip():
            cfg["api_key"] = api_key_in.strip()
        cfg["modele_ia"] = modele_in
        cfg["ntfy_topic"] = ntfy_in.strip()
        if gh_token_in.strip():
            cfg["github_token"] = gh_token_in.strip()
        cfg["github_repo"] = gh_repo_in.strip()
        pousser_fichier_github(FICHIER_CONFIG, cfg, cfg, "Mise à jour config Buteur-Quant")
        st.success("✅ Configuration enregistrée !")
        time.sleep(0.5)
        st.rerun()

# =====================================================================
# CHARGEMENT DES DONNÉES DU JOUR
# =====================================================================
cache_matchs = lire_json(FICHIER_MATCHS, {"date": "", "matchs": [], "filtres_fermes": 0})
if cache_matchs.get("date") != date_aujourdhui or not cache_matchs.get("matchs"):
    matchs_du_jour, nb_fermes = recuperer_programme_espn(cfg, date_aujourdhui)
    cache_matchs = {"date": date_aujourdhui, "matchs": matchs_du_jour, "filtres_fermes": nb_fermes}
    ecrire_json_local(FICHIER_MATCHS, cache_matchs)

matchs_du_jour = cache_matchs.get("matchs", [])
nb_filtres_fermes = cache_matchs.get("filtres_fermes", 0)
analyses = lire_json(FICHIER_ANALYSES, {})
live_data = lire_json(FICHIER_LIVE, {})

# Filtrage par ligues actives
ligues_set = set(cfg.get("ligues_actives", []))
matchs_filtres = [m for m in matchs_du_jour if m.get("competition") in ligues_set]
matchs_audites = [m for m in matchs_filtres if m["affiche"] in analyses]
matchs_en_attente = [m for m in matchs_filtres if m["affiche"] not in analyses]
nb_h60 = sum(1 for m in matchs_audites if analyses.get(m["affiche"], {}).get("h60_verrouille"))

# =====================================================================
# EN-TÊTE PRINCIPAL & NAVIGATION 4 ONGLETS
# =====================================================================
st.markdown(f"""
<div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:8px;">
    <div>
        <span style="font-size:1.35rem; font-weight:800;">⚽ BUTEUR-QUANT PRO</span><br>
        <span style="font-size:0.8rem; color:#94a3b8;">{cfg.get('modele_ia')} • Filtre Ouvert {'ON' if cfg.get('filtre_ultra_ouvert') else 'OFF'} ({nb_filtres_fermes} fermés écartés)</span>
    </div>
    <div style="text-align:right;">
        <span style="background:#1e293b; padding:5px 10px; border-radius:8px; font-size:0.82rem;">📅 {date_lisible}</span>
    </div>
</div>
""", unsafe_allow_html=True)

# Compteurs live pour la barre d'onglets
nb_ppp = sum(1 for v in live_data.values() if v.get("niveau_alerte") == 3)
nb_pp = sum(1 for v in live_data.values() if v.get("niveau_alerte") == 2)

col_n1, col_n2 = st.columns(2)
with col_n1:
    if st.button(f"① DIRECT RADAR 🌲 +++ ({nb_ppp}) • 🌿 ++ ({nb_pp})", use_container_width=True,
                 type="primary" if st.session_state["onglet_actif"] == 1 else "secondary"):
        st.session_state["onglet_actif"] = 1
        st.rerun()
    if st.button(f"③ PROGRAMME & AUDITS 📋 {len(matchs_audites)}/{len(matchs_filtres)} • 🟢 {nb_h60} H-60", use_container_width=True,
                 type="primary" if st.session_state["onglet_actif"] == 3 else "secondary"):
        st.session_state["onglet_actif"] = 3
        st.rerun()
with col_n2:
    if st.button("② TICKETS COMBINÉS 🎟️ Paliers >5 • >10 • >20", use_container_width=True,
                 type="primary" if st.session_state["onglet_actif"] == 2 else "secondary"):
        st.session_state["onglet_actif"] = 2
        st.rerun()
    if st.button("④ BILAN & STATS LIVES 🏆", use_container_width=True,
                 type="primary" if st.session_state["onglet_actif"] == 4 else "secondary"):
        st.session_state["onglet_actif"] = 4
        st.rerun()

st.markdown("---")

# =====================================================================
# ONGLET ① : DIRECT RADAR EN TEMPS RÉEL
# =====================================================================
if st.session_state["onglet_actif"] == 1:
    c_top1, c_top2 = st.columns(2)
    with c_top1:
        if st.button("🔔 Tester alarme + Push Android", use_container_width=True):
            jouer_son_alerte()
            ok = envoyer_push_ntfy(
                "TEST BUTEUR-QUANT PRO",
                "Ton radar live et tes notifications Android sont opérationnels !",
                cfg.get("ntfy_topic", "")
            )
            if ok:
                st.success("✅ Alarme jouée et notification Push envoyée !")
            else:
                st.warning("⚠️ Alarme locale jouée (vérifie le canal ntfy dans la barre latérale).")
    with c_top2:
        if st.button("🔄 Actualiser le Direct Live", use_container_width=True):
            live_data, new_al = scanner_direct_espn(matchs_filtres, analyses, live_data, cfg)
            if new_al:
                jouer_son_alerte()
            st.rerun()

    # Scan automatique léger au chargement de l'onglet 1
    live_data, alertes_live = scanner_direct_espn(matchs_filtres, analyses, live_data, cfg)
    if alertes_live:
        jouer_son_alerte()
        for al in alertes_live:
            st.success(f"🚨 NOUVELLE ALERTE : {al}")

    # Tri : alertes +++ en haut, puis ++, puis matchs en direct
    matchs_live_tries = sorted(
        [v for v in live_data.values() if v.get("competition") in ligues_set or not v.get("competition")],
        key=lambda x: (-x.get("niveau_alerte", 0), -x.get("minute", 0))
    )

    if not matchs_live_tries:
        st.info("📡 Aucun match audité en direct à cette minute. Dès le coup d'envoi (ou via le bouton 'Envoyer ce match vers le Direct Live' dans l'onglet ③), les matchs apparaîtront ici automatiquement.")
    else:
        st.markdown(f"### 🔴 Matchs en Direct ({len(matchs_live_tries)})")
        for m_live in matchs_live_tries:
            niv = m_live.get("niveau_alerte", 0)
            classe_carte = "bq-card-alert-max" if niv == 3 else ("bq-card-alert-mid" if niv == 2 else "bq-card")
            badge_al = "🌲 RADAR +++" if niv == 3 else ("🌿 RADAR ++" if niv == 2 else "")

            buteurs_txt = " • ".join(m_live.get("buteurs", []))
            bloc_buteurs = f'<div style="background:#064e3b; color:#a7f3d0; padding:6px 10px; border-radius:8px; font-size:0.82rem; margin-top:8px;">⚽ Buteurs : {buteurs_txt}</div>' if buteurs_txt else ""

            lignes_joueurs_html = ""
            for j in m_live.get("joueurs", []):
                tag_j = ""
                if j.get("a_marque"):
                    tag_j = '<span style="background:#10b981; color:#022c22; padding:2px 6px; border-radius:6px; font-weight:700; font-size:0.75rem; margin-right:6px;">⚽ 1 BUT</span>'
                if j.get("sot", 0) > 0:
                    tag_j += f'<span style="background:#7f1d1d; color:#fecaca; padding:2px 6px; border-radius:6px; font-weight:700; font-size:0.75rem; margin-right:6px;">🎯 {j["sot"]} cadré(s)</span>'
                if j.get("alerte"):
                    tag_j += f'<span style="background:#f59e0b; color:#1e1b4b; padding:2px 6px; border-radius:6px; font-weight:800; font-size:0.75rem;">🚨 {j["alerte"]}</span>'

                lignes_joueurs_html += f"""
                <div class="bq-player-row">
                    <div style="display:flex; justify-content:space-between; align-items:center;">
                        <span><b>{j['nom']}</b> <span style="color:#94a3b8; font-size:0.82rem;">({j['equipe']})</span></span>
                        <span style="color:#38bdf8; font-weight:700;">Live {j['score_live']} (+{j['delta']}) • @{j['cote']}</span>
                    </div>
                    <div style="margin-top:4px;">{tag_j}</div>
                </div>
                """

            st.markdown(f"""
            <div class="{classe_carte}">
                <div style="display:flex; justify-content:space-between; align-items:center;">
                    <span><span class="bq-badge-comp">{m_live.get('competition', '').upper()}</span> <b>{m_live['affiche']}</b></span>
                    <span class="bq-badge-live">{m_live.get('score', '0 — 0')} • {m_live.get('minute', 0)}'</span>
                </div>
                <div style="color:#34d399; font-weight:800; font-size:0.85rem; margin-top:4px;">{badge_al}</div>
                {bloc_buteurs}
                {lignes_joueurs_html}
            </div>
            """, unsafe_allow_html=True)

# =====================================================================
# ONGLET ② : TICKETS COMBINÉS AUTOMATIQUES (MATCHS OUVERTS)
# =====================================================================
elif st.session_state["onglet_actif"] == 2:
    st.markdown("### 🎟️ Générateur de Tickets Combinés (Matchs Ouverts)")
    candidats = []
    for m in matchs_audites:
        ana = analyses.get(m["affiche"], {})
        for j in ana.get("joueurs", []):
            proba = float(j.get("proba", 0))
            cote = float(j.get("cote", 1.0))
            if proba >= 78.0 and cote >= 1.65:
                candidats.append({
                    "affiche": m["affiche"],
                    "heure": m["heure"],
                    "competition": m["competition"],
                    "nom": j["nom"],
                    "equipe": j["equipe"],
                    "proba": proba,
                    "cote": cote,
                    "h60": j.get("titulaire_h60", None)
                })

    candidats.sort(key=lambda x: (-x["proba"], -x["cote"]))

    if len(candidats) < 2:
        st.info("⏳ En attente de plus de matchs audités pour composer les paliers >5, >10 et >20.")
    else:
        paliers = [
            ("🟢 Ticket Sécurité (Cote cible > 5)", 5.0),
            ("🟠 Ticket Valeur (Cote cible > 10)", 10.0),
            ("🔴 Ticket Fun / Gros Gain (Cote cible > 20)", 20.0),
        ]
        for titre_palier, cible in paliers:
            sel = []
            cote_tot = 1.0
            matchs_utilises = set()
            for c in candidats:
                if c["affiche"] in matchs_utilises:
                    continue
                sel.append(c)
                matchs_utilises.add(c["affiche"])
                cote_tot *= c["cote"]
                if cote_tot >= cible:
                    break

            st.markdown(f"#### {titre_palier} — **Cote totale : @{round(cote_tot, 2)}**")
            for s in sel:
                badge_titu = " 🟢 Titulaire H-60" if s["h60"] is True else ""
                st.markdown(f"- **{s['nom']}** ({s['equipe']}) • *{s['affiche']}* ({s['heure']}) — Proba **{s['proba']}%** • **@{s['cote']}**{badge_titu}")

# =====================================================================
# ONGLET ③ : PROGRAMME & AUDITS IA + AJOUT MANUEL
# =====================================================================
elif st.session_state["onglet_actif"] == 3:
    st.success(
        f"🌐 **Chargement & Audit Automatisés ({cfg.get('modele_ia')})** : "
        f"**{len(matchs_filtres)}** matchs ouverts sélectionnés ({nb_filtres_fermes} matchs fermés écartés à 0 €). "
        f"(**{len(matchs_audites)}/{len(matchs_filtres)}** audité(s))."
    )

    c_a1, c_a2, c_a3 = st.columns(3)
    with c_a1:
        if st.button(f"🔄 Forcer recharge matchs ({date_lisible})", use_container_width=True):
            matchs_du_jour, nb_fermes = recuperer_programme_espn(cfg, date_aujourdhui)
            cache_matchs = {"date": date_aujourdhui, "matchs": matchs_du_jour, "filtres_fermes": nb_fermes}
            ecrire_json_local(FICHIER_MATCHS, cache_matchs)
            st.rerun()
    with c_a2:
        lancer_lot = st.button(f"⚡ Auditer le reste ({len(matchs_en_attente)} en attente)", type="primary", use_container_width=True)
    with c_a3:
        if st.button("🟢 Forcer sync H-60 maintenant (0 €)", use_container_width=True):
            analyses, maj = verifier_compos_h60(matchs_filtres, analyses, cfg)
            if maj:
                st.success("✅ Compositions H-60 mises à jour !")
            else:
                st.info("ℹ️ Aucune nouvelle compo officielle disponible pour le moment.")

    # Exécution d'un lot d'audits (manuel ou pilote auto)
    now_ts = time.time()
    eligibles = [
        m for m in matchs_en_attente
        if now_ts - st.session_state["erreurs_session"].get(m["affiche"], 0) > 300
    ]

    if lancer_lot and eligibles:
        lot = eligibles[:6]
        barre = st.progress(0)
        statut_box = st.empty()
        for idx, m_item in enumerate(lot, start=1):
            statut_box.info(f"Audit IA ({cfg.get('modele_ia')}) en cours ({idx}/{len(lot)}) : **{m_item['affiche']}**...")
            try:
                res = auditer_match_gemini(m_item, cfg)
                analyses[m_item["affiche"]] = res
                pousser_fichier_github(FICHIER_ANALYSES, analyses, cfg, f"Audit {m_item['affiche']}")
            except Exception as err:
                st.session_state["erreurs_session"][m_item["affiche"]] = time.time()
                st.warning(f"Erreur sur {m_item['affiche']} : {err}")
                break
            barre.progress(idx / len(lot))
        st.rerun()

    # Tableau du programme filtré
    st.markdown(f"### 🟢 Matchs ouverts du {date_lisible} — Championnats choisis")
    st.caption(f"{len(matchs_en_attente)} en attente • {len(matchs_audites)} audité(s) • {nb_filtres_fermes} fermés écartés gratuitement")

    if matchs_filtres:
        lignes_tableau = []
        for m in matchs_filtres:
            est_ok = m["affiche"] in analyses
            h60_ok = analyses.get(m["affiche"], {}).get("h60_verrouille", False)
            statut_txt = "✅ Audité" + (" (H-60)" if h60_ok else "") if est_ok else "⏳ Attente"
            lignes_tableau.append({
                "Heure": m["heure"],
                "Statut": statut_txt,
                "Compétition": m["competition"],
                "Affiche": m["affiche"],
                "Signal": m.get("tag_ouverture", "")
            })
        st.dataframe(lignes_tableau, use_container_width=True, hide_index=True)

    # Consultation d'un match audité + Envoi manuel vers le Direct Live
    if matchs_audites:
        st.markdown("### 📊 Résultats des matchs audités")
        choix_aff = st.selectbox("Consulter l'analyse d'un match :", [m["affiche"] for m in matchs_audites])
        if choix_aff and choix_aff in analyses:
            ana_sel = analyses[choix_aff]
            st.markdown(f"**{ana_sel['affiche']}** ({ana_sel['competition']} • {ana_sel['heure']}) — xG estimé : **{ana_sel.get('xg_estime', 'N/A')}**")
            st.write(ana_sel.get("resume_tactique", ""))
            for j in ana_sel.get("joueurs", []):
                titu_badge = " 🟢 Titulaire H-60" if j.get("titulaire_h60") is True else (" 🔴 Remplaçant H-60" if j.get("titulaire_h60") is False else "")
                st.markdown(f"- **{j['nom']}** ({j['equipe']}) — Proba **{j['proba']}%** • **@{j['cote']}**{titu_badge} : *{j.get('argument', '')}*")

            if st.button("📡 Envoyer ce match vers le Direct Live", type="primary", use_container_width=True):
                live_data[choix_aff] = {
                    "affiche": choix_aff,
                    "competition": ana_sel.get("competition", ""),
                    "heure": ana_sel.get("heure", ""),
                    "id_espn": ana_sel.get("id_espn", ""),
                    "slug_espn": ana_sel.get("slug_espn", ""),
                    "score": "0 — 0",
                    "minute": 1,
                    "buteurs": [],
                    "niveau_alerte": 0,
                    "joueurs": [
                        {
                            "nom": j["nom"],
                            "equipe": j["equipe"],
                            "proba_base": j["proba"],
                            "score_live": j["proba"],
                            "delta": 0.0,
                            "cote": j["cote"],
                            "sot": 0,
                            "a_marque": False,
                            "alerte": ""
                        }
                        for j in ana_sel.get("joueurs", [])
                    ]
                }
                ecrire_json_local(FICHIER_LIVE, live_data)
                st.session_state["onglet_actif"] = 1
                st.rerun()

    # Tiroir d'ajout manuel d'un match hors liste
    with st.expander("➕ Analyser manuellement un match hors liste", expanded=False):
        with st.form("form_ajout_manuel"):
            aff_man = st.text_input("Affiche exacte (ex: Real Madrid - Barcelone)")
            comp_man = st.selectbox("Compétition", options=list(COMPETITIONS_ESPN.keys()))
            heure_man = st.text_input("Heure du match", value="21:00")
            sub_man = st.form_submit_button("Auditer ce match", use_container_width=True)
            if sub_man and aff_man.strip():
                parties = [p.strip() for p in aff_man.split("-")]
                m_man = {
                    "id_espn": "",
                    "slug_espn": COMPETITIONS_ESPN.get(comp_man, ""),
                    "competition": comp_man,
                    "affiche": aff_man.strip(),
                    "domicile": parties[0] if len(parties) > 0 else aff_man.strip(),
                    "exterieur": parties[1] if len(parties) > 1 else "",
                    "heure": heure_man.strip(),
                    "ts_kickoff": 0,
                    "etat": "pre",
                    "tag_ouverture": "Ajout manuel",
                    "date_jour": date_aujourdhui
                }
                try:
                    res_m = auditer_match_gemini(m_man, cfg)
                    analyses[m_man["affiche"]] = res_m
                    pousser_fichier_github(FICHIER_ANALYSES, analyses, cfg, f"Audit manuel {m_man['affiche']}")
                    st.success(f"✅ {m_man['affiche']} audité avec succès !")
                    st.rerun()
                except Exception as e_man:
                    st.error(f"Erreur audit manuel : {e_man}")

# =====================================================================
# ONGLET ④ : BILAN & STATS LIVES
# =====================================================================
elif st.session_state["onglet_actif"] == 4:
    st.markdown("### 🏆 Bilan & Historique des Matchs Audités")
    st.metric("Matchs audités en mémoire", len(analyses))
    if analyses:
        for aff_b, data_b in list(analyses.items())[-15:]:
            top_j = data_b.get("joueurs", [{}])[0]
            st.markdown(f"- **{aff_b}** ({data_b.get('competition', '')}) — Cible #1 : **{top_j.get('nom', 'N/A')}** ({top_j.get('proba', 0)}% • @{top_j.get('cote', 0)})")

# =====================================================================
# PILOTE AUTOMATIQUE EN ARRIÈRE-PLAN (25 SECONDES)
# =====================================================================
@st.fragment(run_every="25s")
def pilote_automatique_background():
    if not cfg.get("pilote_auto", True):
        return
    ana_bg = lire_json(FICHIER_ANALYSES, {})
    m_bg = lire_json(FICHIER_MATCHS, {}).get("matchs", [])
    ligues_bg = set(cfg.get("ligues_actives", []))
    en_attente_bg = [
        m for m in m_bg
        if m.get("competition") in ligues_bg
        and m["affiche"] not in ana_bg
        and time.time() - st.session_state["erreurs_session"].get(m["affiche"], 0) > 300
    ]
    if en_attente_bg and cfg.get("api_key"):
        for m_auto in en_attente_bg[:2]:
            try:
                res_auto = auditer_match_gemini(m_auto, cfg)
                ana_bg[m_auto["affiche"]] = res_auto
                pousser_fichier_github(FICHIER_ANALYSES, ana_bg, cfg, f"Auto-audit {m_auto['affiche']}")
            except Exception:
                st.session_state["erreurs_session"][m_auto["affiche"]] = time.time()
                break

    # Vérification gratuite des compos H-60
    verifier_compos_h60([m for m in m_bg if m.get("competition") in ligues_bg], ana_bg, cfg)

pilote_automatique_background()
