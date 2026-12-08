import os
import re
import time
import html
import json
import urllib.request
import itertools
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

def maintenant_fr() -> datetime:
    return datetime.now(ZoneInfo("Europe/Paris")).replace(tzinfo=None)

import pandas as pd
import streamlit as st
import streamlit.components.v1 as components
from google import genai
from google.genai import types

import moteur_buteur as mb

BASE_DIR = os.path.dirname(os.path.abspath(__file__))


def _esc(val) -> str:
    return html.escape(str(val if val is not None else ""))


def _cle_tri_date(date_str: str) -> datetime:
    try:
        return datetime.strptime(str(date_str).strip(), "%d/%m/%Y")
    except Exception:
        return datetime.min


# ==============================================================================
# CHAMPIONNATS DISPONIBLES & FILTRAGE AUTOMATIQUE
# ==============================================================================
LIGUES_ESPN_BUTEUR = [
    ("fra.1", "Ligue 1"),
    ("eng.1", "Premier League"),
    ("esp.1", "La Liga"),
    ("ita.1", "Serie A"),
    ("ger.1", "Bundesliga"),
    ("ned.1", "Eredivisie"),
    ("por.1", "Liga Portugal"),
    ("bel.1", "Pro League"),
    ("uefa.champions", "Ligue des Champions"),
    ("uefa.europa", "Ligue Europa"),
    ("uefa.europa.conf", "Conference League"),
]
TOUS_NOMS_LIGUES = [nom for _, nom in LIGUES_ESPN_BUTEUR]

_CACHE_ESPN_SB: dict[str, tuple[float, dict]] = {}


def _espn_scoreboard_json(slug: str, date_iso: str, timeout: float = 4.0) -> dict:
    cle = f"{slug}_{date_iso}"
    maintenant = time.time()
    entree = _CACHE_ESPN_SB.get(cle)
    if entree and (maintenant - entree[0]) < 60.0:
        return entree[1]
    url = f"https://site.api.espn.com/apis/site/v2/sports/soccer/{slug}/scoreboard?dates={date_iso}"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = json.loads(r.read().decode("utf-8"))
    _CACHE_ESPN_SB[cle] = (maintenant, data)
    return data


def recuperer_affiches_jour_espn(dt_cible: date, ligues_choisies: list = None) -> list:
    date_iso = dt_cible.strftime("%Y%m%d")
    affiches = []
    filtre_actif = set(ligues_choisies) if ligues_choisies else set(TOUS_NOMS_LIGUES)
    ligues_cibles = [(s, n) for s, n in LIGUES_ESPN_BUTEUR if n in filtre_actif]

    def _fetch_ligue(item):
        slug, nom_ligue = item
        res_local = []
        try:
            data = _espn_scoreboard_json(slug, date_iso, timeout=4.0)
            for ev in data.get("events", []):
                compx = ev.get("competitions", [{}])[0].get("competitors", [])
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


def recuperer_compos_espn_autonome(match_nom: str, dt_cible: date, competition_hint: str = "") -> dict | None:
    if hasattr(mb, "recuperer_compos_espn_auto"):
        try:
            return mb.recuperer_compos_espn_auto(match_nom, dt_cible)
        except Exception:
            pass
    parties = [p.strip() for p in re.split(r"\s+-\s+|\s+vs\s+", match_nom, flags=re.I) if p.strip()]
    if len(parties) < 2:
        return None
    h_n, a_n = mb.norm_txt(parties[0]), mb.norm_txt(parties[1])
    date_iso = dt_cible.strftime("%Y%m%d")
    ligues_ordonnees = sorted(
        LIGUES_ESPN_BUTEUR,
        key=lambda item: 0 if competition_hint and item[1].lower() == competition_hint.strip().lower() else 1,
    )
    for slug, _ in ligues_ordonnees:
        try:
            data = _espn_scoreboard_json(slug, date_iso, timeout=4.0)
            for ev in data.get("events", []):
                comp = ev.get("competitions", [{}])[0]
                comps = comp.get("competitors", [])
                home = next((c["team"]["displayName"] for c in comps if c.get("homeAway") == "home"), "")
                away = next((c["team"]["displayName"] for c in comps if c.get("homeAway") == "away"), "")
                if (h_n in mb.norm_txt(home) or mb.norm_txt(home) in h_n) and (a_n in mb.norm_txt(away) or mb.norm_txt(away) in a_n):
                    ev_id = ev.get("id")
                    st_type = (comp.get("status") or {}).get("type", {})
                    min_live = int(re.sub(r"\D", "", str((comp.get("status") or {}).get("displayClock", "0"))[:3]) or 0)
                    sd = int(next((c.get("score", 0) for c in comps if c.get("homeAway") == "home"), 0) or 0)
                    se = int(next((c.get("score", 0) for c in comps if c.get("homeAway") == "away"), 0) or 0)

                    url_sum = f"https://site.api.espn.com/apis/site/v2/sports/soccer/{slug}/summary?event={ev_id}"
                    req_s = urllib.request.Request(url_sum, headers={"User-Agent": "Mozilla/5.0"})
                    with urllib.request.urlopen(req_s, timeout=4) as rs:
                        sum_data = json.loads(rs.read().decode("utf-8"))
                    tits, remps = [], []
                    stats_j = {}
                    for r_team in sum_data.get("rosters", []):
                        for ent in r_team.get("roster", []):
                            nm_p = (ent.get("athlete") or {}).get("displayName", "")
                            if not nm_p:
                                continue
                            if ent.get("starter"):
                                tits.append(nm_p)
                            else:
                                remps.append(nm_p)
                            st_map = {str(s.get("name", "")).lower(): s.get("value", 0) for s in ent.get("stats", [])}
                            stats_j[nm_p] = {
                                "buts": int(float(st_map.get("totalgoals") or st_map.get("goals") or 0)),
                                "passes_d": int(float(st_map.get("goalassists") or st_map.get("assists") or 0)),
                                "tirs_cadres": int(float(st_map.get("shotsontarget") or 0)),
                                "tirs_totaux": int(float(st_map.get("totalshots") or 0)),
                                "cartons_jaunes": int(float(st_map.get("yellowcards") or 0)),
                                "remplace": bool(ent.get("subbedOut", False)),
                            }

                    buteurs_chronologie = []
                    for det in comp.get("details", []):
                        txt_d = str((det.get("type") or {}).get("text", "")).lower()
                        clk_d = str((det.get("clock") or {}).get("displayValue", "")).strip()
                        aths = det.get("athletesInvolved", [])
                        if "substitution" in txt_d and len(aths) >= 2:
                            nm_sorti = aths[-1].get("displayName", "")
                            if nm_sorti:
                                stats_j.setdefault(nm_sorti, {"buts": 0, "passes_d": 0, "tirs_cadres": 0, "tirs_totaux": 0, "cartons_jaunes": 0, "remplace": True})
                                stats_j[nm_sorti]["remplace"] = True
                        for ath in aths:
                            nm_a = ath.get("displayName", "")
                            if nm_a and ("goal" in txt_d or "penalty" in txt_d):
                                stats_j.setdefault(nm_a, {"buts": 0, "passes_d": 0, "tirs_cadres": 0, "tirs_totaux": 0, "cartons_jaunes": 0, "remplace": False})
                                stats_j[nm_a]["buts"] = max(stats_j[nm_a]["buts"], 1)
                                lbl_b = f"⚽ {nm_a} ({clk_d})" if clk_d else f"⚽ {nm_a}"
                                if lbl_b not in buteurs_chronologie:
                                    buteurs_chronologie.append(lbl_b)

                    return {
                        "compos_publiees": len(tits) >= 18,
                        "source": "ESPN Live",
                        "titulaires": tits,
                        "remplacants": remps,
                        "absents": [],
                        "live_events": st_type.get("state") in ("in", "post"),
                        "termine": st_type.get("state") == "post",
                        "minute_live": min_live,
                        "score_dom": sd,
                        "score_ext": se,
                        "faits_match": st_type.get("description", ""),
                        "buteurs_live_liste": buteurs_chronologie,
                        "stats_joueurs_live": stats_j,
                    }
        except Exception:
            continue
    return None


# =====================================================================
# 1. CONFIGURATION PAGE & DESIGN MOBILE / DESKTOP
# =====================================================================
st.set_page_config(page_title="Buteur_Quant Pro", page_icon="⚽", layout="wide", initial_sidebar_state="collapsed")

st.markdown("""
<style>
    .stApp { background: linear-gradient(180deg, #090f1d 0%, #050811 100%); color: #f8fafc; font-family: "Inter", "Segoe UI", system-ui, sans-serif; }
    footer, #MainMenu, .stDeployButton { visibility: hidden; display: none !important; }
    header[data-testid="stHeader"] { background: rgba(5, 8, 17, 0.7) !important; backdrop-filter: blur(8px); }
    .block-container { padding-top: 1.0rem !important; padding-bottom: 2.5rem !important; max-width: 1420px; }
    section[data-testid="stSidebar"] { background: #0a1120 !important; border-right: 1px solid rgba(148, 163, 184, 0.14) !important; }

    .top-bar { display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 0.8rem; background: #0f172a; border: 1px solid rgba(148, 163, 184, 0.16); border-left: 5px solid #38bdf8; border-radius: 14px; padding: 0.85rem 1.2rem; margin-bottom: 0.85rem; }
    .top-bar-title { font-size: 1.32rem; font-weight: 900; letter-spacing: -0.02em; color: #ffffff; }
    .top-bar-sub { font-size: 0.80rem; color: #94a3b8; margin-top: 0.12rem; }
    .status-chip { display: inline-block; padding: 0.26rem 0.70rem; border-radius: 999px; font-size: 0.76rem; font-weight: 800; background: #1e293b; border: 1px solid rgba(148, 163, 184, 0.25); color: #e2e8f0; margin: 0.15rem 0.25rem 0 0; }
    .status-chip-ok     { background: rgba(16, 185, 129, 0.18); border-color: #34d399; color: #6ee7b7; }
    .status-chip-darkg  { background: #065f46; border-color: #10b981; color: #ecfdf5; }
    .status-chip-lightg { background: rgba(74, 222, 128, 0.20); border-color: #4ade80; color: #bbf7d0; }

    div.stButton > button, button[data-testid="stBaseButton-primary"], button[data-testid="baseButton-primary"], button[data-testid="stBaseButton-secondary"], button[data-testid="baseButton-secondary"] {
        border-radius: 11px !important; font-weight: 800 !important; font-size: 0.88rem !important;
        padding: 0.54rem 0.90rem !important; min-height: 46px !important; transition: all 0.15s ease !important;
    }
    div.stButton > button[kind="primary"], button[data-testid="stBaseButton-primary"], button[data-testid="baseButton-primary"] {
        background: linear-gradient(135deg, #0284c7 0%, #0369a1 100%) !important; color: #ffffff !important; border: 1px solid #38bdf8 !important;
    }
    div.stButton > button[kind="secondary"], button[data-testid="stBaseButton-secondary"], button[data-testid="baseButton-secondary"] {
        background: #131c31 !important; color: #cbd5e1 !important; border: 1px solid rgba(148, 163, 184, 0.22) !important;
    }

    /* LES 4 GRANDS ONGLETS PLEINE LARGEUR */
    div.stElementContainer:has(.nav-marker) + div[data-testid="stHorizontalBlock"],
    div[data-testid="stElementContainer"]:has(.nav-marker) + div[data-testid="stHorizontalBlock"] {
        background: #0d1424 !important; border: 1px solid rgba(148, 163, 184, 0.22) !important;
        border-radius: 16px !important; padding: 0.45rem !important; margin-bottom: 1.0rem !important; gap: 0.50rem !important;
    }
    div.stElementContainer:has(.nav-marker) + div[data-testid="stHorizontalBlock"] button,
    div[data-testid="stElementContainer"]:has(.nav-marker) + div[data-testid="stHorizontalBlock"] button {
        min-height: 68px !important; border-radius: 13px !important; padding: 0.65rem 0.90rem !important;
        text-align: left !important; justify-content: flex-start !important;
    }
    div.stElementContainer:has(.nav-marker) + div[data-testid="stHorizontalBlock"] button p,
    div[data-testid="stElementContainer"]:has(.nav-marker) + div[data-testid="stHorizontalBlock"] button p {
        font-size: 0.92rem !important; font-weight: 800 !important; line-height: 1.30 !important; white-space: pre-line !important;
    }
    div.stElementContainer:has(.nav-marker) + div[data-testid="stHorizontalBlock"] > div:nth-child(1) button[kind="primary"],
    div.stElementContainer:has(.nav-marker) + div[data-testid="stHorizontalBlock"] > div:nth-child(1) button[data-testid="baseButton-primary"],
    div.stElementContainer:has(.nav-marker) + div[data-testid="stHorizontalBlock"] > div:nth-child(1) button[data-testid="stBaseButton-primary"],
    div[data-testid="stElementContainer"]:has(.nav-marker) + div[data-testid="stHorizontalBlock"] [data-testid="stColumn"]:nth-child(1) button[data-testid="stBaseButton-primary"] {
        background: linear-gradient(135deg, rgba(6, 95, 70, 0.65) 0%, rgba(15, 23, 42, 0.96) 100%) !important;
        border: 2px solid #10b981 !important; color: #ffffff !important;
    }
    div.stElementContainer:has(.nav-marker) + div[data-testid="stHorizontalBlock"] > div:nth-child(2) button[kind="primary"],
    div.stElementContainer:has(.nav-marker) + div[data-testid="stHorizontalBlock"] > div:nth-child(2) button[data-testid="baseButton-primary"],
    div.stElementContainer:has(.nav-marker) + div[data-testid="stHorizontalBlock"] > div:nth-child(2) button[data-testid="stBaseButton-primary"],
    div[data-testid="stElementContainer"]:has(.nav-marker) + div[data-testid="stHorizontalBlock"] [data-testid="stColumn"]:nth-child(2) button[data-testid="stBaseButton-primary"] {
        background: linear-gradient(135deg, rgba(245, 158, 11, 0.35) 0%, rgba(15, 23, 42, 0.96) 100%) !important;
        border: 2px solid #fbbf24 !important; color: #ffffff !important;
    }
    div.stElementContainer:has(.nav-marker) + div[data-testid="stHorizontalBlock"] > div:nth-child(3) button[kind="primary"],
    div.stElementContainer:has(.nav-marker) + div[data-testid="stHorizontalBlock"] > div:nth-child(3) button[data-testid="baseButton-primary"],
    div.stElementContainer:has(.nav-marker) + div[data-testid="stHorizontalBlock"] > div:nth-child(3) button[data-testid="stBaseButton-primary"],
    div[data-testid="stElementContainer"]:has(.nav-marker) + div[data-testid="stHorizontalBlock"] [data-testid="stColumn"]:nth-child(3) button[data-testid="stBaseButton-primary"] {
        background: linear-gradient(135deg, rgba(2, 132, 199, 0.38) 0%, rgba(15, 23, 42, 0.96) 100%) !important;
        border: 2px solid #38bdf8 !important; color: #ffffff !important;
    }
    div.stElementContainer:has(.nav-marker) + div[data-testid="stHorizontalBlock"] > div:nth-child(4) button[kind="primary"],
    div.stElementContainer:has(.nav-marker) + div[data-testid="stHorizontalBlock"] > div:nth-child(4) button[data-testid="baseButton-primary"],
    div.stElementContainer:has(.nav-marker) + div[data-testid="stHorizontalBlock"] > div:nth-child(4) button[data-testid="stBaseButton-primary"],
    div[data-testid="stElementContainer"]:has(.nav-marker) + div[data-testid="stHorizontalBlock"] [data-testid="stColumn"]:nth-child(4) button[data-testid="stBaseButton-primary"] {
        background: linear-gradient(135deg, rgba(16, 185, 129, 0.42) 0%, rgba(6, 78, 59, 0.92) 100%) !important;
        border: 2px solid #34d399 !important; color: #ffffff !important;
    }

    /* LES 3 BOUTONS COLORÉS DU RADAR LIVE : TOUTES / +++ VERT FONCÉ / ++ VERT CLAIR */
    div[data-testid="stElementContainer"]:has(.radar-filter-marker) + div[data-testid="stHorizontalBlock"],
    div.stElementContainer:has(.radar-filter-marker) + div[data-testid="stHorizontalBlock"] {
        background: #0b1120 !important; border: 1px solid rgba(148, 163, 184, 0.18) !important;
        border-radius: 14px !important; padding: 0.45rem !important; margin: 0.65rem 0 1.0rem 0 !important; gap: 0.55rem !important;
    }
    div[data-testid="stElementContainer"]:has(.radar-filter-marker) + div[data-testid="stHorizontalBlock"] [data-testid="stColumn"]:nth-child(2) button,
    div.stElementContainer:has(.radar-filter-marker) + div[data-testid="stHorizontalBlock"] > div:nth-child(2) button {
        background: linear-gradient(135deg, #064e3b 0%, #065f46 100%) !important;
        border: 2px solid #10b981 !important; color: #ecfdf5 !important;
        box-shadow: 0 3px 12px rgba(6, 95, 70, 0.45) !important;
    }
    div[data-testid="stElementContainer"]:has(.radar-filter-marker) + div[data-testid="stHorizontalBlock"] [data-testid="stColumn"]:nth-child(3) button,
    div.stElementContainer:has(.radar-filter-marker) + div[data-testid="stHorizontalBlock"] > div:nth-child(3) button {
        background: linear-gradient(135deg, #16a34a 0%, #22c55e 100%) !important;
        border: 2px solid #86efac !important; color: #04130a !important;
        box-shadow: 0 3px 12px rgba(34, 197, 94, 0.35) !important;
    }

    .action-guide {
        display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 0.6rem;
        background: #111b30; border: 1px solid rgba(56, 189, 248, 0.35); border-left: 5px solid #38bdf8;
        border-radius: 12px; padding: 0.78rem 1.1rem; margin-bottom: 0.90rem; font-size: 0.90rem; color: #e2e8f0;
    }
    .action-guide-gold { border-color: rgba(245, 158, 11, 0.45); border-left-color: #fbbf24; }
    .action-guide-ok   { border-color: rgba(16, 185, 129, 0.55); border-left-color: #10b981; background: rgba(6, 78, 59, 0.25); }

    .sec-head { display: flex; justify-content: space-between; align-items: baseline; flex-wrap: wrap; gap: 0.5rem; border-bottom: 1px solid rgba(148, 163, 184, 0.14); padding-bottom: 0.45rem; margin: 1.25rem 0 0.80rem 0; }
    .sec-title { font-size: 1.06rem; font-weight: 900; color: #ffffff; }
    .sec-dot { display: inline-block; width: 10px; height: 10px; border-radius: 50%; margin-right: 0.55rem; vertical-align: middle; }
    .sec-sub { font-size: 0.79rem; color: #94a3b8; font-weight: 600; }

    .match-banner { background: linear-gradient(135deg, #162238 0%, #0f172a 100%); border: 1px solid rgba(56, 189, 248, 0.25); border-left: 5px solid #38bdf8; border-radius: 12px; padding: 0.85rem 1.15rem; margin-bottom: 0.9rem; }
    .match-banner-title { font-size: 1.12rem; font-weight: 900; color: #ffffff; }
    .match-banner-sub { font-size: 0.81rem; color: #94a3b8; margin-top: 0.18rem; }

    /* CARTES DES 2 RADARS LIVE : +++ VERT FONCÉ / ++ VERT CLAIR */
    .live-alert-ppp {
        background: linear-gradient(135deg, rgba(6, 78, 59, 0.76) 0%, rgba(4, 47, 36, 0.88) 50%, #09121e 100%);
        border: 2.5px solid #10b981; border-left: 10px solid #059669;
        border-radius: 16px; padding: 1.05rem 1.2rem; margin-bottom: 0.55rem;
        box-shadow: 0 0 28px rgba(16, 185, 129, 0.28);
    }
    .live-alert-pp {
        background: linear-gradient(135deg, rgba(22, 163, 74, 0.34) 0%, rgba(20, 83, 45, 0.50) 50%, #0b1322 100%);
        border: 2px solid #4ade80; border-left: 10px solid #22c55e;
        border-radius: 16px; padding: 1.05rem 1.2rem; margin-bottom: 0.55rem;
        box-shadow: 0 0 22px rgba(74, 222, 128, 0.20);
    }

    .badge-tier-ppp {
        font-size: 0.84rem; font-weight: 900; padding: 0.26rem 0.72rem; border-radius: 8px;
        background: #065f46; color: #ecfdf5; border: 1.5px solid #34d399; letter-spacing: 0.03em;
    }
    .badge-tier-pp {
        font-size: 0.84rem; font-weight: 900; padding: 0.26rem 0.72rem; border-radius: 8px;
        background: #4ade80; color: #04130a; border: 1.5px solid #bbf7d0; letter-spacing: 0.03em;
    }
    .badge-age-alert {
        font-size: 0.78rem; font-weight: 800; padding: 0.24rem 0.64rem; border-radius: 8px;
        background: rgba(56, 189, 248, 0.16); color: #bae6fd; border: 1px solid rgba(56, 189, 248, 0.38);
    }

    .live-match-strip {
        display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 0.55rem;
        background: rgba(6, 11, 22, 0.88); border: 1px solid rgba(148, 163, 184, 0.28);
        border-radius: 10px; padding: 0.58rem 0.90rem; margin-bottom: 0.80rem;
    }
    .live-match-name { font-size: 1.16rem; font-weight: 900; color: #ffffff; letter-spacing: -0.01em; }
    .live-comp-badge {
        font-size: 0.74rem; font-weight: 900; padding: 0.20rem 0.56rem; border-radius: 6px;
        background: rgba(56, 189, 248, 0.18); color: #38bdf8; border: 1px solid rgba(56, 189, 248, 0.42);
        margin-right: 0.45rem; text-transform: uppercase;
    }
    .live-clock-badge {
        font-size: 0.85rem; font-weight: 900; padding: 0.24rem 0.68rem; border-radius: 8px;
        background: rgba(239, 68, 68, 0.25); color: #fca5a5; border: 1px solid #ef4444;
    }
    .live-player-row {
        display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 0.55rem;
        margin-bottom: 0.58rem;
    }
    .live-player-name { font-size: 1.30rem; font-weight: 900; color: #ffffff; }
    .live-team-sub { font-size: 0.90rem; font-weight: 700; color: #cbd5e1; margin-left: 0.40rem; }
    .live-market-ppp { font-size: 0.90rem; font-weight: 900; padding: 0.34rem 0.86rem; border-radius: 8px; background: #10b981; color: #03150e; }
    .live-market-pp  { font-size: 0.90rem; font-weight: 900; padding: 0.34rem 0.86rem; border-radius: 8px; background: #4ade80; color: #04130a; }

    .live-proofs-box {
        background: rgba(15, 23, 42, 0.85); border: 1px solid rgba(148, 163, 184, 0.16);
        border-radius: 9px; padding: 0.62rem 0.85rem; font-size: 0.86rem; color: #f1f5f9; line-height: 1.5;
    }
    .live-radar-empty {
        background: #0f172a; border: 1px dashed rgba(148, 163, 184, 0.32);
        border-radius: 14px; padding: 1.25rem 1.1rem; text-align: center; color: #94a3b8; margin-bottom: 1rem;
    }

    /* ENCADRÉS DES MATCHS EN COURS */
    .ongoing-card {
        background: linear-gradient(155deg, #111c33 0%, #0b1222 100%);
        border: 1px solid rgba(56, 189, 248, 0.32); border-left: 5px solid #ef4444;
        border-radius: 15px; padding: 1rem 1.15rem; margin-bottom: 0.95rem;
        box-shadow: 0 6px 20px rgba(2, 6, 23, 0.45);
    }
    .ongoing-hdr {
        display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 0.5rem;
        padding-bottom: 0.6rem; margin-bottom: 0.65rem; border-bottom: 1px solid rgba(148, 163, 184, 0.16);
    }
    .ongoing-ko {
        font-size: 0.78rem; font-weight: 900; padding: 0.20rem 0.56rem; border-radius: 6px;
        background: #1e293b; color: #e2e8f0; border: 1px solid rgba(148, 163, 184, 0.28); margin-right: 0.45rem;
    }
    .ongoing-teams { font-size: 1.10rem; font-weight: 900; color: #ffffff; }
    .ongoing-score-box {
        display: flex; align-items: center; gap: 0.5rem;
        background: #060b16; border: 1px solid rgba(239, 68, 68, 0.55);
        border-radius: 9px; padding: 0.28rem 0.78rem;
    }
    .ongoing-score { font-size: 1.16rem; font-weight: 900; color: #ffffff; letter-spacing: 0.04em; }
    .ongoing-min { font-size: 0.82rem; font-weight: 900; color: #fca5a5; }
    .ongoing-scorers-bar {
        background: rgba(16, 185, 129, 0.14); border: 1px solid rgba(52, 211, 153, 0.35);
        border-radius: 8px; padding: 0.45rem 0.75rem; margin-bottom: 0.65rem;
        font-size: 0.83rem; font-weight: 800; color: #6ee7b7;
    }
    .ongoing-player-line {
        display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 0.45rem;
        background: rgba(15, 23, 42, 0.82); border: 1px solid rgba(148, 163, 184, 0.14);
        border-radius: 8px; padding: 0.48rem 0.72rem; margin-bottom: 0.38rem; font-size: 0.84rem;
    }
    .ongoing-player-hit {
        background: rgba(6, 78, 59, 0.38) !important; border-color: #10b981 !important;
    }

    /* CARTES TICKETS COMBINÉS + STATUTS JEUX DU JOUR */
    .combi-card { background: #10182b; border: 1px solid rgba(148, 163, 184, 0.20); border-radius: 14px; padding: 1rem 1.15rem; margin-bottom: 0.45rem; }
    .combi-card-safest {
        border: 2.5px solid #10b981 !important;
        background: linear-gradient(155deg, rgba(6, 78, 59, 0.42) 0%, #0d1729 65%) !important;
        box-shadow: 0 0 26px rgba(16, 185, 129, 0.22);
    }
    .combi-card-won  { border: 2.5px solid #10b981 !important; background: linear-gradient(155deg, rgba(6, 95, 70, 0.55) 0%, #091815 65%) !important; }
    .combi-card-lost { border: 2px solid #ef4444 !important; background: linear-gradient(155deg, rgba(127, 29, 29, 0.38) 0%, #10182b 65%) !important; opacity: 0.90; }
    .combi-card-live { border: 2px solid #f59e0b !important; background: linear-gradient(155deg, rgba(120, 53, 15, 0.35) 0%, #10182b 65%) !important; }

    .combi-hdr { display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 0.5rem; margin-bottom: 0.7rem; padding-bottom: 0.5rem; border-bottom: 1px solid rgba(148, 163, 184, 0.15); }
    .combi-title { font-size: 0.98rem; font-weight: 900; color: #ffffff; }
    .combi-odds { font-size: 1.05rem; font-weight: 900; padding: 0.24rem 0.72rem; border-radius: 8px; }
    .safest-crown {
        display: inline-block; font-size: 0.74rem; font-weight: 900; padding: 0.20rem 0.62rem; border-radius: 7px;
        background: #10b981; color: #04130d; margin-left: 0.45rem; letter-spacing: 0.02em;
    }
    .ev-crown {
        display: inline-block; font-size: 0.74rem; font-weight: 900; padding: 0.20rem 0.62rem; border-radius: 7px;
        background: #fbbf24; color: #050810; margin-left: 0.45rem; letter-spacing: 0.02em;
    }
    .st-pill-gagnant {
        display: inline-block; font-size: 0.78rem; font-weight: 900; padding: 0.22rem 0.68rem; border-radius: 7px;
        background: #10b981; color: #04130d; margin-left: 0.45rem;
    }
    .st-pill-perdant {
        display: inline-block; font-size: 0.78rem; font-weight: 900; padding: 0.22rem 0.68rem; border-radius: 7px;
        background: #ef4444; color: #ffffff; margin-left: 0.45rem;
    }
    .st-pill-encours {
        display: inline-block; font-size: 0.78rem; font-weight: 900; padding: 0.22rem 0.68rem; border-radius: 7px;
        background: rgba(245, 158, 11, 0.24); border: 1px solid #fbbf24; color: #fde68a; margin-left: 0.45rem;
    }

    .ko-badge-av { display: inline-block; font-size: 0.74rem; font-weight: 900; padding: 0.20rem 0.62rem; border-radius: 7px; background: rgba(16, 185, 129, 0.18); border: 1px solid #34d399; color: #6ee7b7; margin-left: 0.45rem; }
    .ko-badge-live { display: inline-block; font-size: 0.74rem; font-weight: 900; padding: 0.20rem 0.62rem; border-radius: 7px; background: rgba(239, 68, 68, 0.22); border: 1px solid #f87171; color: #fca5a5; margin-left: 0.45rem; }

    .combi-leg { background: rgba(15, 23, 42, 0.85); border: 1px solid rgba(148, 163, 184, 0.15); border-radius: 10px; padding: 0.62rem 0.85rem; margin-bottom: 0.48rem; display: flex; justify-content: space-between; align-items: center; gap: 0.65rem; font-size: 0.86rem; }
    .combi-leg-won { background: rgba(6, 78, 59, 0.42) !important; border: 1.5px solid #10b981 !important; }
    .combi-leg-lost { background: rgba(127, 29, 29, 0.28) !important; border: 1px solid rgba(239, 68, 68, 0.45) !important; opacity: 0.78; }

    .mkt-pill-buteur {
        display: inline-block; font-size: 0.76rem; font-weight: 900; padding: 0.20rem 0.58rem; border-radius: 6px;
        background: rgba(244, 63, 94, 0.24); border: 1px solid #fb7185; color: #ffe4e6; margin-right: 0.45rem; letter-spacing: 0.03em;
    }
    .mkt-pill-passeur {
        display: inline-block; font-size: 0.76rem; font-weight: 900; padding: 0.20rem 0.58rem; border-radius: 6px;
        background: rgba(14, 165, 233, 0.26); border: 1px solid #38bdf8; color: #e0f2fe; margin-right: 0.45rem; letter-spacing: 0.03em;
    }
    .mkt-pill-decisif {
        display: inline-block; font-size: 0.76rem; font-weight: 900; padding: 0.20rem 0.58rem; border-radius: 6px;
        background: rgba(168, 85, 247, 0.26); border: 1px solid #c084fc; color: #f3e8ff; margin-right: 0.45rem; letter-spacing: 0.03em;
    }
    .leg-hit-badge {
        display: inline-block; font-size: 0.76rem; font-weight: 900; padding: 0.20rem 0.62rem; border-radius: 6px;
        background: #10b981; color: #04130d; margin-left: 0.45rem;
    }
    .leg-miss-badge {
        display: inline-block; font-size: 0.74rem; font-weight: 900; padding: 0.18rem 0.55rem; border-radius: 6px;
        background: rgba(239, 68, 68, 0.25); border: 1px solid #f87171; color: #fca5a5; margin-left: 0.45rem;
    }
    .leg-live-badge {
        display: inline-block; font-size: 0.72rem; font-weight: 800; padding: 0.16rem 0.50rem; border-radius: 6px;
        background: rgba(245, 158, 11, 0.20); border: 1px solid #fbbf24; color: #fde68a; margin-left: 0.45rem;
    }
    .over-badge { display: inline-block; font-size: 0.68rem; font-weight: 900; padding: 0.12rem 0.45rem; border-radius: 5px; background: rgba(245, 158, 11, 0.18); border: 1px solid rgba(251, 191, 36, 0.50); color: #fbbf24; margin-left: 0.35rem; }
    .pen-badge { display: inline-block; font-size: 0.68rem; font-weight: 900; padding: 0.12rem 0.45rem; border-radius: 5px; background: rgba(16, 185, 129, 0.18); border: 1px solid rgba(52, 211, 153, 0.50); color: #34d399; margin-left: 0.35rem; }

    .kpi-mini { background: #10182b; border: 1px solid rgba(148, 163, 184, 0.18); border-radius: 12px; padding: 0.80rem 1rem; margin-bottom: 0.85rem; }
    .kpi-mini-lbl { font-size: 0.72rem; color: #94a3b8; font-weight: 800; text-transform: uppercase; letter-spacing: 0.05em; }
    .kpi-mini-val { font-size: 1.48rem; font-weight: 900; color: #ffffff; margin-top: 0.15rem; }

    textarea, input, div[data-baseweb="textarea"] > div, div[data-baseweb="input"] > div, div[data-baseweb="base-input"] {
        background-color: #0e1628 !important; color: #f8fafc !important; -webkit-text-fill-color: #f8fafc !important;
        border-color: rgba(148, 163, 184, 0.28) !important; caret-color: #38bdf8 !important;
    }
    button[data-testid="stExpandSidebarButton"], button[data-testid="baseButton-header"] {
        background-color: #1e293b !important; color: #38bdf8 !important; border: 1px solid #38bdf8 !important; border-radius: 8px !important;
    }
    div[data-testid="stExpander"] { background: #0e1628 !important; border: 1px solid rgba(148, 163, 184, 0.18) !important; border-radius: 12px !important; }
    div[role="radiogroup"] label, div[role="radiogroup"] label p, div[role="radiogroup"] span,
    div[data-testid="stCheckbox"] label, div[data-testid="stCheckbox"] p { color: #f8fafc !important; font-weight: 800 !important; }
</style>
""", unsafe_allow_html=True)

components.html(
    """
    <script>
    (function() {
        const w = window.parent || window;
        if (!w._bqAudioInit) {
            w._bqAudioInit = true;
            w._bqPlayAlarm = function() {
                try {
                    const AC = w.AudioContext || w.webkitAudioContext;
                    if (!w._bqCtx) w._bqCtx = new AC();
                    if (w._bqCtx.state === "suspended") w._bqCtx.resume();
                    const ctx = w._bqCtx;
                    const notes = [880, 1174.66, 1318.51, 1760, 2093, 2637];
                    notes.forEach((freq, i) => {
                        const osc = ctx.createOscillator();
                        const gain = ctx.createGain();
                        osc.type = "triangle";
                        osc.frequency.setValueAtTime(freq, ctx.currentTime + i * 0.14);
                        gain.gain.setValueAtTime(0.001, ctx.currentTime + i * 0.14);
                        gain.gain.exponentialRampToValueAtTime(0.42, ctx.currentTime + i * 0.14 + 0.03);
                        gain.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + i * 0.14 + 0.36);
                        osc.connect(gain); gain.connect(ctx.destination);
                        osc.start(ctx.currentTime + i * 0.14);
                        osc.stop(ctx.currentTime + i * 0.14 + 0.38);
                    });
                } catch(e) {}
            };
            const unlock = function() {
                try {
                    const AC = w.AudioContext || w.webkitAudioContext;
                    if (!w._bqCtx) w._bqCtx = new AC();
                    if (w._bqCtx.state === "suspended") w._bqCtx.resume();
                } catch(e) {}
            };
            w.document.addEventListener("click", unlock, { passive: true });
            w.document.addEventListener("keydown", unlock, { passive: true });
        }
    })();
    </script>
    """,
    height=0,
)


# =====================================================================
# 2. PERSISTANCE LOCALE & CLOUD (SECRETS + CONFIG + NTFY PUSH ANDROID)
# =====================================================================
FICHIER_CONFIG = os.path.join(BASE_DIR, "config_buteur.json")
FICHIER_CONFIG_TURF = os.path.abspath(os.path.join(BASE_DIR, "..", "Turf_Quant", "config_locale.json"))
FICHIER_ANALYSES = os.path.join(BASE_DIR, "analyses_buteur.json")
FICHIER_LIVE = os.path.join(BASE_DIR, "live_buteur.json")
FICHIER_COTES_COMBIS = os.path.join(BASE_DIR, "cotes_combis_buteur.json")
FICHIER_JEUX_JOUES = os.path.join(BASE_DIR, "jeux_joues_buteur.json")
FICHIER_ALERTES_HISTO = os.path.join(BASE_DIR, "alertes_radar_histo.json")


def _lire_secret_streamlit(nom: str, defaut: str = "") -> str:
    try:
        if nom in st.secrets:
            return str(st.secrets[nom]).strip()
    except Exception:
        pass
    return os.environ.get(nom, defaut)


def charger_config() -> dict:
    cfg = {}
    for p in (FICHIER_CONFIG, FICHIER_CONFIG_TURF):
        if os.path.exists(p):
            try:
                with open(p, "r", encoding="utf-8") as f:
                    cfg.update(json.load(f))
            except Exception:
                pass
    ligues_def = ["Ligue 1", "Premier League", "La Liga", "Serie A", "Bundesliga", "Ligue des Champions"]
    ligues_sauv = cfg.get("ligues_choisies")
    if not isinstance(ligues_sauv, list) or not ligues_sauv:
        ligues_sauv = ligues_def
    return {
        "api_key": cfg.get("api_key") or _lire_secret_streamlit("GEMINI_API_KEY", ""),
        "odds_api_key": cfg.get("odds_api_key") or _lire_secret_streamlit("ODDS_API_KEY", ""),
        "ntfy_topic": cfg.get("ntfy_topic") or _lire_secret_streamlit("NTFY_TOPIC", ""),
        "ligues_choisies": ligues_sauv,
        "audit_auto_actif": bool(cfg.get("audit_auto_actif", True)),
    }


def sauvegarder_config(api_k: str, odds_k: str, ntfy_top: str, ligues_list: list, audit_auto: bool):
    with open(FICHIER_CONFIG, "w", encoding="utf-8") as f:
        json.dump({
            "api_key": api_k.strip(),
            "odds_api_key": odds_k.strip(),
            "ntfy_topic": ntfy_top.strip(),
            "ligues_choisies": ligues_list,
            "audit_auto_actif": bool(audit_auto),
        }, f, ensure_ascii=False, indent=2)


def charger_json(path: str) -> dict:
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}
    return {}


def sauver_json(path: str, data: dict):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def _purger_anciens_matchs(d: dict, jours_max: int = 7) -> dict:
    if not isinstance(d, dict) or len(d) <= 15:
        return d
    limite = (maintenant_fr() - timedelta(days=jours_max)).date()
    propre = {}
    for k, v in d.items():
        dt_str = v.get("date", "") if isinstance(v, dict) else ""
        if not dt_str and "|" in str(k):
            dt_str = str(k).split("|", 1)[0].strip()
        try:
            if datetime.strptime(str(dt_str).strip(), "%d/%m/%Y").date() >= limite:
                propre[k] = v
        except Exception:
            propre[k] = v
    return propre


def charger_analyses() -> dict: return charger_json(FICHIER_ANALYSES)
def charger_live() -> dict: return charger_json(FICHIER_LIVE)
def charger_cotes_combis() -> dict: return charger_json(FICHIER_COTES_COMBIS)
def charger_jeux_joues() -> dict: return charger_json(FICHIER_JEUX_JOUES)
def charger_alertes_histo() -> dict: return charger_json(FICHIER_ALERTES_HISTO)


def sauvegarder_analyse(cle: str, payload: dict):
    toutes = _purger_anciens_matchs(charger_analyses())
    toutes[cle] = payload
    sauver_json(FICHIER_ANALYSES, toutes)


def sauvegarder_live(cle: str, payload: dict):
    tous = _purger_anciens_matchs(charger_live())
    tous[cle] = payload
    sauver_json(FICHIER_LIVE, tous)


def sauvegarder_live_lot(maj_dict: dict):
    if not maj_dict:
        return
    tous = _purger_anciens_matchs(charger_live())
    tous.update(maj_dict)
    sauver_json(FICHIER_LIVE, tous)
def sauvegarder_cotes_combis(d: dict):
    cur = charger_cotes_combis()
    cur.update(d)
    sauver_json(FICHIER_COTES_COMBIS, cur)


def basculer_jeu_joue(jeu_id: str, actif: bool, payload: dict = None):
    tous = charger_jeux_joues()
    if actif and payload:
        if jeu_id not in tous:
            payload_save = dict(payload)
            payload_save["ajoute_a"] = maintenant_fr().strftime("%H:%M:%S")
            tous[jeu_id] = payload_save
    else:
        tous.pop(jeu_id, None)
    sauver_json(FICHIER_JEUX_JOUES, tous)


def envoyer_notification_android_ntfy(topic: str, titre: str, message: str, priorite: str = "high") -> bool:
    if not topic or not topic.strip():
        return False
    try:
        url = f"https://ntfy.sh/{topic.strip()}"
        req = urllib.request.Request(
            url,
            data=message.encode("utf-8"),
            headers={
                "Title": titre.encode("ascii", "ignore").decode("ascii") or "Alerte Buteur Live",
                "Priority": priorite,
                "Tags": "soccer,rotating_light" if priorite == "urgent" else "soccer,zap",
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=4):
            return True
    except Exception:
        return False


def get_gemini_client(key: str):
    return genai.Client(api_key=key.strip()) if (key and key.strip()) else None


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


# =====================================================================
# SYSTÈME EXPERT 2 RADARS LIVE VERTS (+++ VERT FONCÉ / ++ VERT CLAIR)
# + MAINTIEN 15 MIN DES ALERTES DÉCLENCHÉES (PLUS DE DISPARITION À 45s)
# =====================================================================
DUREE_MEMOIRE_TIR_SEC = 12 * 60
DUREE_MAINTIEN_ALERTE_SEC = 15 * 60
DUREE_MAX_ALERTE_SEC = 18 * 60


def evaluer_2_radars_live(j: dict, minute: int, score_dom: int, score_ext: int, faits_match: str = "", match_nom: str = "") -> tuple[str, list, str]:
    if bool(j.get("Remplacé", False)):
        return "", [], ""
    sc_live = float(j.get("Score Live", 0.0))
    sc_pm = float(j.get("Score Pré-Match", 0.0))
    if int(j.get("Cartons Jaunes", 0)) >= 1:
        return "", [], ""

    buts = int(j.get("Buts Live", 0))
    passes = int(j.get("Passes D Live", 0))
    crea_xa = float(j.get("Créativité xA", 6.5))
    tirs_cad = int(j.get("Tirs Cadrés", 0))
    tirs_tot = int(j.get("Tirs Totaux", 0))
    ts_tir = float(j.get("Ts Dernier Tir") or 0.0)
    tir_recent_12m = (int(j.get("Delta Tirs 10m", 0)) >= 1) or (ts_tir > 0 and (time.time() - ts_tir) <= DUREE_MEMOIRE_TIR_SEC)

    cote_live = float(j.get("Cote Buteur Live") or j.get("Cote Buteur") or 0.0)
    est_over = bool(j.get("Match Ouvert", False))
    est_pen = bool(j.get("Penalty Taker", False))

    if buts >= 1 and (crea_xa < 8.8 or passes >= 1):
        return "", [], ""

    marche_conseille = "🎯 BUTEUR"
    if buts >= 1 and crea_xa >= 8.8:
        marche_conseille = "🅰️ PASSEUR"
    elif passes >= 1:
        marche_conseille = "🎯 BUTEUR"
    elif tirs_cad < 2 and cote_live >= 2.35:
        marche_conseille = "⚡ DÉCISIF (Buteur ou Passeur)"
    elif crea_xa >= 9.0 and tirs_cad == 0:
        marche_conseille = "🅰️ PASSEUR"

    parties = [p.strip() for p in re.split(r"\s+-\s+|\s+vs\s+", str(match_nom or ""), flags=re.I) if p.strip()]
    eq_j = mb.norm_txt(j.get("Équipe", ""))
    equipe_menee = False
    if len(parties) >= 2 and eq_j:
        h_n, a_n = mb.norm_txt(parties[0]), mb.norm_txt(parties[1])
        if (eq_j in h_n or h_n in eq_j) and score_dom < score_ext:
            equipe_menee = True
        elif (eq_j in a_n or a_n in eq_j) and score_ext < score_dom:
            equipe_menee = True

    sup_num = "rouge" in faits_match.lower()
    siege_actif = "siège" in faits_match.lower()

    preuves = []
    if tir_recent_12m:
        preuves.append("⚡ Tir récent (< 12 min)")
    if tirs_cad >= 2:
        preuves.append(f"🎯 {tirs_cad} tirs cadrés / {tirs_tot} tirs")
    elif tirs_cad == 1:
        preuves.append(f"🎯 {tirs_cad} tir cadré / {tirs_tot} tirs")
    if sup_num:
        preuves.append("🟥 Supériorité numérique")
    if siege_actif:
        preuves.append("🌊 Siège offensif")
    if equipe_menee:
        preuves.append(f"🔥 Favori mené au score ({score_dom}-{score_ext}) — Cote remontée")
    elif abs(score_dom - score_ext) <= 1 and minute >= 30:
        preuves.append(f"⚖️ Score serré ({score_dom}-{score_ext})")
    if "super-sub" in str(j.get("Contexte", "")).lower():
        preuves.append("🚀 Super-sub frais")
    if est_over:
        preuves.append("🔥 Match Ouvert (Over)")
    if est_pen:
        preuves.append("🎯 Tireur Penalty N°1")

    cote_ok_ppp = (cote_live == 0.0 or cote_live >= 2.10)
    volume_ok_ppp = (tirs_cad >= 2) or (tirs_cad >= 1 and tirs_tot >= 4 and tir_recent_12m)
    if 25 <= minute <= 72 and sc_live >= 93.0 and volume_ok_ppp and cote_ok_ppp and len(preuves) >= 3:
        return "+++", preuves, marche_conseille

    cote_ok_pp = (cote_live == 0.0 or cote_live >= 2.30)
    if 35 <= minute <= 70 and sc_pm >= 82.0 and (equipe_menee or sup_num) and tirs_cad >= 1 and cote_ok_pp and len(preuves) >= 3:
        return "++", preuves, marche_conseille

    return "", preuves, marche_conseille


def _formater_age_alerte(ts_debut: float, heure_debut: str) -> str:
    ecoule_sec = max(0, int(time.time() - float(ts_debut)))
    mins = ecoule_sec // 60
    if mins == 0:
        return f"🆕 À l'instant ({heure_debut})"
    return f"🕒 Tombée à {heure_debut} (il y a {mins} min)"


def filtrer_alertes_2_radars_live(tous_live: dict, date_str: str, ligues_choisies: list = None) -> list:
    histo = charger_alertes_histo()
    maintenant_ts = time.time()
    heure_now_str = maintenant_fr().strftime("%H:%M")
    filtre_l = set(ligues_choisies) if ligues_choisies else set(TOUS_NOMS_LIGUES)

    cands = []
    sigs_valides = set()

    for lv in tous_live.values():
        if lv.get("date") != date_str or lv.get("termine"):
            continue
        if lv.get("competition") not in filtre_l:
            continue
        m_cur = int(lv.get("minute", 0))
        if m_cur > 78:
            continue
        sd, se = int(lv.get("score_dom", 0)), int(lv.get("score_ext", 0))
        faits = str(lv.get("faits_match", ""))

        for j in lv.get("classement_live", []):
            # Conditions d'arrêt définitif : joueur remplacé, carton jaune ou but déjà marqué
            if bool(j.get("Remplacé", False)):
                continue
            if int(j.get("Cartons Jaunes", 0)) >= 1:
                continue
            if int(j.get("Buts Live", 0)) >= 1 and float(j.get("Créativité xA", 6.5)) < 8.8:
                continue

            sig = f"{date_str}|{lv['match']}|{j['Joueur']}"
            tier, preuves, marche_c = evaluer_2_radars_live(j, m_cur, sd, se, faits, lv.get("match", ""))

            # Maintien de l'alerte pendant 15 min une fois déclenchée (tant qu'il n'y a ni but ni carton ni > 78')
            if not tier and sig in histo:
                meta_ex = histo[sig]
                if (maintenant_ts - float(meta_ex.get("ts_debut", 0.0))) <= DUREE_MAINTIEN_ALERTE_SEC:
                    tier = meta_ex.get("tier_initial", "++")
                    marche_c = meta_ex.get("marche_initial", "🎯 BUTEUR")
                    preuves = meta_ex.get("preuves_initiales") or [
                        f"🎯 {int(j.get('Tirs Cadrés', 0))} tir(s) cadré(s)",
                        f"📊 Score Live {j.get('Score Live')}/100",
                    ]

            if not tier:
                continue

            if sig not in histo:
                histo[sig] = {
                    "ts_debut": maintenant_ts,
                    "heure_debut": heure_now_str,
                    "tier_initial": tier,
                    "marche_initial": marche_c,
                    "preuves_initiales": preuves,
                }
            meta = histo[sig]
            age_sec = maintenant_ts - float(meta.get("ts_debut", maintenant_ts))
            if age_sec > DUREE_MAX_ALERTE_SEC:
                continue

            sigs_valides.add(sig)
            item = dict(j)
            item["sig_alerte"] = sig
            item["radar_tier"] = tier
            item["ts_debut"] = float(meta.get("ts_debut", maintenant_ts))
            item["heure_debut"] = str(meta.get("heure_debut", heure_now_str))
            item["age_label"] = _formater_age_alerte(item["ts_debut"], item["heure_debut"])
            item["match"] = lv["match"]
            item["competition"] = lv["competition"]
            item["minute"] = m_cur
            item["score_match"] = f"{sd} - {se}"
            item["preuves_ultra"] = preuves
            item["marche_conseille"] = marche_c
            cands.append(item)

    histo_propre = {k: v for k, v in histo.items() if k in sigs_valides}
    if histo_propre != histo:
        sauver_json(FICHIER_ALERTES_HISTO, histo_propre)

    # Tri chronologique strict : de la plus récente à la moins récente
    cands.sort(key=lambda x: x.get("ts_debut", 0.0), reverse=True)
    return cands


def jouer_sonnerie_alerte_pc():
    components.html(
        """
        <script>
        (function() {
            const w = window.parent || window;
            if (typeof w._bqPlayAlarm === "function") {
                w._bqPlayAlarm();
            } else {
                try {
                    const AC = w.AudioContext || w.webkitAudioContext;
                    const ctx = new AC();
                    [880, 1174.66, 1318.51, 1760, 2093, 2637].forEach((freq, i) => {
                        const osc = ctx.createOscillator();
                        const gain = ctx.createGain();
                        osc.type = "triangle";
                        osc.frequency.setValueAtTime(freq, ctx.currentTime + i * 0.14);
                        gain.gain.setValueAtTime(0.001, ctx.currentTime + i * 0.14);
                        gain.gain.exponentialRampToValueAtTime(0.42, ctx.currentTime + i * 0.14 + 0.03);
                        gain.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + i * 0.14 + 0.36);
                        osc.connect(gain); gain.connect(ctx.destination);
                        osc.start(ctx.currentTime + i * 0.14);
                        osc.stop(ctx.currentTime + i * 0.14 + 0.38);
                    });
                } catch(e) {}
            }
        })();
        </script>
        """,
        height=0,
    )


def verifier_et_sonner_opportunites_partout(date_str: str, ligues_choisies: list = None, ntfy_topic: str = ""):
    cands = filtrer_alertes_2_radars_live(charger_live(), date_str, ligues_choisies)
    sigs_u = {c["sig_alerte"] for c in cands}
    deja = st.session_state.get("alertes_deja_sonnees", set())
    nouvelles = sigs_u - deja
    if nouvelles:
        jouer_sonnerie_alerte_pc()
        for c in cands:
            if c["sig_alerte"] in nouvelles and ntfy_topic:
                tier_lbl = "+++ VERT FONCE (SIEGE)" if c["radar_tier"] == "+++" else "++ VERT CLAIR (CONTRE-PIED)"
                titre_n = f"[{tier_lbl}] {c['Joueur']} - {c['match']}"
                msg_n = (
                    f"{c['marche_conseille']} | Score {c['Score Live']}/100 | Cote ~{c['Cote Buteur Live']:.2f}\n"
                    f"Min {c['minute']}' ({c['score_match']}) - {c['competition']}\n"
                    f"Preuves: {', '.join(c['preuves_ultra'][:3])}"
                )
                envoyer_notification_android_ntfy(
                    ntfy_topic,
                    titre_n,
                    msg_n,
                    priorite="urgent" if c["radar_tier"] == "+++" else "high",
                )
    st.session_state["alertes_deja_sonnees"] = (deja & sigs_u) | nouvelles


def render_section(titre: str, sous_titre: str = "", dot_color: str = "#38bdf8"):
    st.markdown(
        f'<div class="sec-head">'
        f'<div class="sec-title"><span class="sec-dot" style="background:{dot_color};"></span>{_esc(titre)}</div>'
        f'<div class="sec-sub">{_esc(sous_titre)}</div>'
        f'</div>',
        unsafe_allow_html=True,
    )


# =====================================================================
# 3. MOTEUR IA (AUDIT PRÉ-MATCH + H-60 + LIVE COTES FRANÇAISES ANJ)
# =====================================================================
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


def appliquer_verdict_compos_sur_analyse(val_analyse: dict, verdict_compo: dict) -> dict:
    tits = [mb.norm_txt(x) for x in verdict_compo.get("titulaires", []) if x]
    remps = [mb.norm_txt(x) for x in verdict_compo.get("remplacants", []) if x]
    abss = [mb.norm_txt(x) for x in verdict_compo.get("absents", []) if x]
    if not tits:
        return val_analyse
    jb_maj = []
    for jb in val_analyse.get("joueurs_bruts", []):
        j_cop = dict(jb)
        nj = mb.norm_txt(j_cop.get("nom", ""))
        toks = [t for t in nj.split() if len(t) >= 3]
        if any(nj in a or a in nj or (toks and toks[-1] in a) for a in abss):
            j_cop["statut_compo"] = "ABSENT"
        elif any(nj in r or r in nj or (toks and toks[-1] in r) for r in remps):
            j_cop["statut_compo"] = "BANC"
        elif any(nj in t or t in nj or (toks and toks[-1] in t) for t in tits):
            j_cop["statut_compo"] = "TITULAIRE OFFICIEL"
        jb_maj.append(j_cop)
    res_calc = mb.analyser_match_buteurs(
        match_nom=val_analyse["match"], competition=val_analyse["competition"],
        date_match=val_analyse["date"], joueurs_bruts=jb_maj,
        contexte_match=val_analyse.get("contexte_match") or {}, mode_h60=True,
    )
    res_calc["source_compo"] = verdict_compo.get("source", "ESPN / Web")
    res_calc["heure"] = val_analyse.get("heure", "")
    nv = dict(val_analyse)
    nv["joueurs_bruts"] = jb_maj
    nv["resultat"] = res_calc
    nv["maj"] = maintenant_fr().strftime("%H:%M")
    return nv


def _extraire_stats_espn_live_match(match_nom: str, date_str: str, competition_hint: str = "") -> dict | None:
    try:
        dt_m = datetime.strptime(str(date_str).strip(), "%d/%m/%Y").date()
        res_espn = recuperer_compos_espn_autonome(match_nom, dt_m, competition_hint=competition_hint)
        if res_espn and res_espn.get("live_events"):
            return res_espn
    except Exception:
        pass
    return None


def _recuperer_cotes_live_odds_api(match_nom: str, odds_api_key: str) -> dict:
    if not odds_api_key or not odds_api_key.strip():
        return {}
    try:
        ts_ev = float(st.session_state.get("_odds_evs_ts", 0.0))
        evs = st.session_state.get("_odds_evs_cache")
        if evs is None or (time.time() - ts_ev) > 180:
            url = f"https://api.the-odds-api.com/v4/sports/soccer/events?apiKey={odds_api_key.strip()}"
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=4) as r:
                evs = json.loads(r.read().decode("utf-8"))
            st.session_state["_odds_evs_cache"] = evs
            st.session_state["_odds_evs_ts"] = time.time()
        parties = [p.strip() for p in re.split(r"\s+-\s+|\s+vs\s+", match_nom, flags=re.I) if p.strip()]
        if len(parties) < 2:
            return {}
        h_n, a_n = mb.norm_txt(parties[0]), mb.norm_txt(parties[1])
        ev_id = None
        for ev in evs:
            eh, ea = mb.norm_txt(ev.get("home_team", "")), mb.norm_txt(ev.get("away_team", ""))
            if (h_n in eh or eh in h_n) and (a_n in ea or ea in a_n):
                ev_id = ev.get("id")
                break
        if not ev_id:
            return {}
        url_o = f"https://api.the-odds-api.com/v4/sports/soccer/events/{ev_id}/odds?apiKey={odds_api_key.strip()}&regions=fr&markets=player_goal_scorer_anytime"
        req_o = urllib.request.Request(url_o, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req_o, timeout=4) as ro:
            od_data = json.loads(ro.read().decode("utf-8"))
        res_c = {}
        for bk in od_data.get("bookmakers", []):
            for mk in bk.get("markets", []):
                if mk.get("key") == "player_goal_scorer_anytime":
                    for out in mk.get("outcomes", []):
                        j_nm = mb.norm_txt(out.get("description") or out.get("name") or "")
                        pr = float(out.get("price") or 0.0)
                        if j_nm and pr > 1.1:
                            res_c[j_nm] = max(res_c.get(j_nm, 0.0), pr)
        return res_c
    except Exception:
        return {}


def recalculer_live_complet(val_analyse: dict, live_existant: dict | None, minute_forcee: int = None, sd_force: int = None, se_force: int = None, faits_forces: str = None, odds_api_key: str = "") -> dict:
    res_pm = val_analyse.get("resultat", {})
    joueurs_pm = res_pm.get("classement_complet", [])
    ctx_m = val_analyse.get("contexte_match") or {}
    est_over = bool(ctx_m.get("match_ouvert_over", False))
    bruts_map = {str(x.get("nom", "")).lower().strip(): x for x in val_analyse.get("joueurs_bruts", [])}
    cotes_mem = charger_cotes_combis()

    m_cur = int(minute_forcee) if minute_forcee is not None else int((live_existant or {}).get("minute", 0))
    sd = int(sd_force) if sd_force is not None else int((live_existant or {}).get("score_dom", 0))
    se = int(se_force) if se_force is not None else int((live_existant or {}).get("score_ext", 0))
    faits = faits_forces if faits_forces is not None else str((live_existant or {}).get("faits_match", ""))
    est_termine = bool((live_existant or {}).get("termine", False))
    buteurs_liste = list((live_existant or {}).get("buteurs_live_liste") or [])

    espn_data = _extraire_stats_espn_live_match(
        val_analyse["match"], val_analyse["date"], competition_hint=val_analyse.get("competition", "")
    )
    if espn_data:
        if minute_forcee is None and espn_data.get("minute_live"):
            m_cur = int(espn_data["minute_live"])
        if sd_force is None and espn_data.get("score_dom") is not None:
            sd = int(espn_data["score_dom"])
        if se_force is None and espn_data.get("score_ext") is not None:
            se = int(espn_data["score_ext"])
        if faits_forces is None and espn_data.get("faits_match"):
            faits = str(espn_data["faits_match"])
        if espn_data.get("termine"):
            est_termine = True
        if espn_data.get("buteurs_live_liste"):
            buteurs_liste = espn_data["buteurs_live_liste"]

    cotes_odds_live = _recuperer_cotes_live_odds_api(val_analyse["match"], odds_api_key)
    prev_map = {j["Joueur"]: j for j in (live_existant or {}).get("classement_live", [])}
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

        def _meme_joueur(n_ref: str, n_espn: str) -> bool:
            a, b = mb.norm_txt(n_ref), mb.norm_txt(n_espn)
            if not a or not b:
                return False
            if a == b:
                return True
            pa, pb = a.split(), b.split()
            if len(pa) >= 2 and len(pb) >= 2 and pa[-1] == pb[-1] and len(pa[-1]) >= 4:
                return pa[0][0] == pb[0][0]
            if len(pa) == 1 and len(pa[0]) >= 5 and pa[0] == pb[-1]:
                return True
            if len(pb) == 1 and len(pb[0]) >= 5 and pb[0] == pa[-1]:
                return True
            return False

        if espn_data and espn_data.get("stats_joueurs_live"):
            for k_e, st_e in espn_data["stats_joueurs_live"].items():
                if _meme_joueur(nom, k_e):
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
    
            if ts_dernier_tir > 0 and (now_ts - ts_dernier_tir) <= DUREE_MEMOIRE_TIR_SEC:
                delta_10m = max(delta_10m, 1)
    
            bonus = 0.0
            if tirs_cad >= 2: bonus += 5.5
            elif tirs_cad == 1: bonus += 2.5
            if tirs_tot >= 4: bonus += 2.0
            if "siège" in faits.lower(): bonus += 3.5
            if "rouge" in faits.lower(): bonus += 7.0
            if abs(sd - se) == 1 and m_cur >= 50: bonus += 5.5
            if "super-sub" in str(j.get("Contexte", "")).lower() and m_cur >= 46: bonus += 4.5
            if est_over: bonus += 2.0
            if pen_taker: bonus += 2.0
    
            malus = 0.0
            if m_cur > 70: malus += (m_cur - 70) * 0.85
            elif m_cur > 55: malus += (m_cur - 55) * 0.35
            elif m_cur > 35: malus += (m_cur - 35) * 0.15
            if cj_l >= 1 and 38 <= m_cur <= 74: malus += 6.5
    
            sc_live = round(max(1.0, min(99.5, sc_base + bonus - malus)), 1)
            cle_j = f"{val_analyse['date']}|{val_analyse['match']}|{nom}"
            cb_pm, _, _ = _lire_cotes_joueur(cotes_mem.get(cle_j) or {})
            cb_pm = cb_pm or float(j.get("Cote Buteur") or 2.40)
    
            cote_reelle_api = 0.0
            for k_o, v_o in cotes_odds_live.items():
                if _meme_joueur(nom, k_o):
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
            tier_r, _, m_cons = evaluer_2_radars_live(row_j, m_cur, sd, se, faits, val_analyse["match"])
            row_j["Conseil Live"] = "🔄 Remplacé" if remplace_l else (f"[{tier_r}] {m_cons}" if tier_r else "⏸ Observation")
            live_rows.append(row_j)

    live_rows.sort(key=lambda x: x["Score Live"], reverse=True)
    return {
        "match": val_analyse["match"], "competition": val_analyse["competition"],
        "date": val_analyse["date"], "heure": val_analyse.get("heure", ""),
        "minute": m_cur, "score_dom": sd, "score_ext": se, "faits_match": faits,
        "buteurs_live_liste": buteurs_liste,
        "termine": est_termine,
        "classement_live": live_rows, "maj_live": maintenant_fr().strftime("%H:%M:%S"),
    }


# =====================================================================
# 4. PILOTE 100 % AUTOMATIQUE (CHARGEMENT + AUDIT + H-60 + LIVE)
# =====================================================================
def executer_pilote_automatique_global(
    date_cible_str: str,
    ligues_choisies: list,
    api_key: str = "",
    modele_ia: str = "gemini-4-hydrogen",
    audit_auto_actif: bool = True,
    odds_api_key: str = "",
    max_audits_cycle: int = 1,
) -> tuple[bool, list]:
    cle_verrou = f"_pilote_lock_{date_cible_str}"
    maintenant_ts = time.time()
    dernier_run = float(st.session_state.get(cle_verrou, 0.0))
    cache_key_aff = f"aff_auto_{date_cible_str}_{'_'.join(sorted(ligues_choisies))}"
    if (maintenant_ts - dernier_run) < 30.0 and cache_key_aff in st.session_state:
        return False, st.session_state.get(cache_key_aff, [])
    st.session_state[cle_verrou] = maintenant_ts

    try:
        dt_cible = datetime.strptime(str(date_cible_str).strip(), "%d/%m/%Y").date()
    except Exception:
        dt_cible = date.today()

    a_bouge = False

    ts_last_scan = float(st.session_state.get(f"{cache_key_aff}_ts", 0.0))
    affiches = st.session_state.get(cache_key_aff)
    if affiches is None or (time.time() - ts_last_scan) > 600:
        affiches = recuperer_affiches_jour_espn(dt_cible, ligues_choisies)
        st.session_state[cache_key_aff] = affiches
        st.session_state[f"{cache_key_aff}_ts"] = time.time()
    st.session_state["affiches_auto_jour"] = affiches

    tous_a_cur = charger_analyses()
    filtre_l = set(ligues_choisies) if ligues_choisies else set(TOUS_NOMS_LIGUES)

    if audit_auto_actif and api_key and api_key.strip() and affiches:
        cli = get_gemini_client(api_key)
        if cli:
            nb_audites_cycle = 0
            erreurs_session = st.session_state.setdefault("erreurs_audit_auto", {})
            if not isinstance(erreurs_session, dict):
                erreurs_session = {}
                st.session_state["erreurs_audit_auto"] = erreurs_session
            for af in affiches:
                if nb_audites_cycle >= max_audits_cycle:
                    break
                cle_m = f"{date_cible_str}|{af['match']}"
                if cle_m in tous_a_cur:
                    continue
                if cle_m in erreurs_session and (time.time() - float(erreurs_session[cle_m])) < 900:
                    continue
                try:
                    res_a = executer_audit_ia_match(
                        cli, modele_ia, af["match"], af["competition"], date_cible_str, af.get("heure", "")
                    )
                    sauvegarder_analyse(cle_m, res_a)
                    tous_a_cur[cle_m] = res_a
                    erreurs_session.pop(cle_m, None)
                    nb_audites_cycle += 1
                    a_bouge = True
                except Exception:
                    erreurs_session[cle_m] = time.time()

    tous_l_cur = charger_live()
    taches_h60 = []
    taches_live = []

    for k_a, v_a in tous_a_cur.items():
        if v_a.get("date") != date_cible_str:
            continue
        if v_a.get("competition") not in filtre_l:
            continue
        st_code, _ = determiner_statut_match_auto(v_a["date"], v_a.get("heure", ""), tous_l_cur.get(k_a))
        if not (v_a.get("resultat") or {}).get("mode_h60") and st_code in ("H60", "EN_COURS"):
            taches_h60.append((k_a, v_a))
        if st_code in ("EN_COURS", "TERMINE") or k_a in tous_l_cur:
            lv_ancien = tous_l_cur.get(k_a)
            if not (lv_ancien and lv_ancien.get("termine")):
                taches_live.append((k_a, v_a, lv_ancien))

    if taches_h60:
        def _job_h60(item):
            k_a, v_a = item
            comp_r = recuperer_compos_espn_autonome(
                v_a["match"], dt_cible, competition_hint=v_a.get("competition", "")
            )
            if comp_r and comp_r.get("compos_publiees"):
                return k_a, appliquer_verdict_compos_sur_analyse(v_a, comp_r)
            return k_a, None

        lot_live_h60 = {}
        with ThreadPoolExecutor(max_workers=min(6, len(taches_h60))) as ex:
            for k_a, v_maj in ex.map(_job_h60, taches_h60):
                if v_maj is not None:
                    tous_a_cur[k_a] = v_maj
                    sauvegarder_analyse(k_a, v_maj)
                    lot_live_h60[k_a] = recalculer_live_complet(
                        v_maj, tous_l_cur.get(k_a), odds_api_key=odds_api_key
                    )
                    tous_l_cur[k_a] = lot_live_h60[k_a]
                    a_bouge = True
        if lot_live_h60:
            sauvegarder_live_lot(lot_live_h60)

    if taches_live:
        def _job_live(item):
            k_a, v_a, lv_ancien = item
            v_travail = tous_a_cur.get(k_a, v_a)
            lv_nouveau = recalculer_live_complet(v_travail, lv_ancien, odds_api_key=odds_api_key)
            return k_a, lv_ancien, lv_nouveau

        lot_live_sauvegarde = {}
        with ThreadPoolExecutor(max_workers=min(6, len(taches_live))) as ex:
            for k_a, lv_ancien, lv_nouveau in ex.map(_job_live, taches_live):
                lot_live_sauvegarde[k_a] = lv_nouveau
                if (
                    not lv_ancien
                    or lv_nouveau.get("minute") != lv_ancien.get("minute")
                    or lv_nouveau.get("score_dom") != lv_ancien.get("score_dom")
                    or lv_nouveau.get("score_ext") != lv_ancien.get("score_ext")
                ):
                    a_bouge = True
        if lot_live_sauvegarde:
            sauvegarder_live_lot(lot_live_sauvegarde)

    return a_bouge, affiches


# =====================================================================
# 5. MOTEUR TICKETS COMBINÉS (TICKET LE PLUS SÛR + 4 PALIERS OPTIMISÉS)
# =====================================================================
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
                    "p_estimee": vb["p_estimee"],
                    "crea_xa": crea_xa, "edge_pct": vb["edge_pct"],
                    "match_over": est_match_over, "pen_taker": pen_taker, "cpa_taker": cpa_taker,
                })
            if sc_p >= seuil_min and cp >= 1.65 and ok_vol_passeur and sc_b < 82.0 and vp["edge_pct"] >= -3.0:
                opts_legs.append({
                    "cle": f"{cle_j}|PASSEUR", "marche_type": "PASSEUR", "date": v_a["date"], "heure": v_a.get("heure", ""),
                    "match": v_a["match"], "joueur": j["Joueur"], "equipe": j["Équipe"],
                    "compo_ok": est_h60, "deja_demarre": deja_dem, "score": round(sc_p, 1),
                    "score_tri": round(sc_p + bonus_tri_p, 1), "cote": round(cp, 2),
                    "p_estimee": vp["p_estimee"],
                    "crea_xa": crea_xa, "edge_pct": vp["edge_pct"],
                    "match_over": est_match_over, "pen_taker": pen_taker, "cpa_taker": cpa_taker,
                })
            if sc_d >= seuil_min and cd >= 1.13 and ok_vol_decisif and vd["edge_pct"] >= -3.0:
                opts_legs.append({
                    "cle": f"{cle_j}|DECISIF", "marche_type": "DECISIF", "date": v_a["date"], "heure": v_a.get("heure", ""),
                    "match": v_a["match"], "joueur": j["Joueur"], "equipe": j["Équipe"],
                    "compo_ok": est_h60, "deja_demarre": deja_dem, "score": round(sc_d, 1),
                    "score_tri": round(sc_d + bonus_tri_d, 1), "cote": round(cd, 2),
                    "p_estimee": vd["p_estimee"],
                    "crea_xa": crea_xa, "edge_pct": vd["edge_pct"],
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


# =====================================================================
# 6. INITIALISATION, PILOTE 100 % AUTO & NAVIGATION MOBILE-FIRST
# =====================================================================
cfg = charger_config()
tous_a_init = charger_analyses()
today_str = date.today().strftime("%d/%m/%Y")
demain_str = (date.today() + timedelta(days=1)).strftime("%d/%m/%Y")

dates_disp = sorted(list({today_str, demain_str} | {v.get("date") for v in tous_a_init.values() if v.get("date")}), key=_cle_tri_date)
if st.session_state.get("date_buteur_ui") not in dates_disp:
    st.session_state["date_buteur_ui"] = today_str

with st.sidebar:
    st.subheader("🏆 Championnats Automatisés")
    ligues_choisies = st.multiselect(
        "Championnats à charger & auditer :",
        options=TOUS_NOMS_LIGUES,
        default=cfg.get("ligues_choisies", ["Ligue 1", "Premier League", "La Liga", "Serie A", "Bundesliga", "Ligue des Champions"]),
    )
    if not ligues_choisies:
        ligues_choisies = ["Ligue 1", "Premier League", "La Liga", "Serie A", "Bundesliga", "Ligue des Champions"]

    st.subheader("⚙️ Pilote Auto & Alertes Mobile")
    date_active = st.selectbox("Journée :", options=dates_disp, key="date_buteur_ui")
    pilote_auto_actif = st.toggle("🤖 Pilote Auto (Matchs + H-60 + Live 45s)", value=True, key="tgl_pilote_global")
    audit_auto_actif = st.toggle("⚡ Audit IA automatique des matchs", value=cfg.get("audit_auto_actif", True))
    ntfy_topic = st.text_input("Canal Push Android (ntfy.sh)", value=cfg.get("ntfy_topic", ""), placeholder="ex: buteur_quant_9942")
    api_key = st.text_input("Clé API Gemini", value=cfg.get("api_key", ""), type="password")
    odds_api_key = st.text_input("Clé The Odds API (cotes FR ANJ)", value=cfg.get("odds_api_key", ""), type="password")
    modele_ia = st.selectbox("Modèle IA", ["gemini-4-hydrogen", "gemini-4-neon"], index=0)
    if st.button("💾 Enregistrer ma config", use_container_width=True):
        sauvegarder_config(api_key, odds_api_key, ntfy_topic, ligues_choisies, audit_auto_actif)
        st.success("Configuration enregistrée !")
        st.rerun()

if pilote_auto_actif:
    if not st.session_state.get("_premier_rendu_ok", False):
        st.session_state["_premier_rendu_ok"] = True
        affiches_jour_auto = st.session_state.get("affiches_auto_jour") or []
    else:
        _, affiches_jour_auto = executer_pilote_automatique_global(
            date_active,
            ligues_choisies=ligues_choisies,
            api_key=api_key,
            modele_ia=modele_ia,
            audit_auto_actif=audit_auto_actif,
            odds_api_key=odds_api_key,
            max_audits_cycle=2,
        )
else:
    affiches_jour_auto = st.session_state.get("affiches_auto_jour") or []

tous_a = charger_analyses()
tous_l = charger_live()
filtre_ligues_set = set(ligues_choisies)

analyses_jour = {k: v for k, v in tous_a.items() if v.get("date") == date_active and v.get("competition") in filtre_ligues_set}
live_jour = {k: v for k, v in tous_l.items() if v.get("date") == date_active and v.get("competition") in filtre_ligues_set}
nb_compos_h60 = sum(1 for v in analyses_jour.values() if (v.get("resultat") or {}).get("mode_h60"))

alertes_2_top = filtrer_alertes_2_radars_live(tous_l, date_active, ligues_choisies)
nb_ppp_top = sum(1 for a in alertes_2_top if a.get("radar_tier") == "+++")
nb_pp_top = sum(1 for a in alertes_2_top if a.get("radar_tier") == "++")

tous_jeux = charger_jeux_joues()
jeux_du_jour = {k: v for k, v in tous_jeux.items() if v.get("date") == date_active}
nb_jeux_jour = len(jeux_du_jour)

chip_pilote = '<span class="status-chip status-chip-ok">🤖 100% AUTO</span>' if pilote_auto_actif else ""
chip_lig = f'<span class="status-chip">🏆 {len(ligues_choisies)} ligue(s)</span>'
chip_ppp = f'<span class="status-chip status-chip-darkg">🌲 +++ {nb_ppp_top}</span>' if nb_ppp_top > 0 else ""
chip_pp = f'<span class="status-chip status-chip-lightg">🌿 ++ {nb_pp_top}</span>' if nb_pp_top > 0 else ""
chip_jeux = f'<span class="status-chip status-chip-ok">🎟️ {nb_jeux_jour} JEU(X)</span>' if nb_jeux_jour > 0 else ""

st.markdown(
    f'<div class="top-bar"><div><div class="top-bar-title">⚽ BUTEUR_QUANT PRO</div>'
    f'<div class="top-bar-sub">Matchs &amp; Championnats Automatisés • Tickets Combinés • Radar Live (+++ / ++)</div></div>'
    f'<div><span class="status-chip">📅 {_esc(date_active)}</span>{chip_lig}{chip_pilote}{chip_ppp}{chip_pp}{chip_jeux}</div></div>',
    unsafe_allow_html=True,
)

if st.session_state.get("onglet_actif") not in ("LIVE", "TICKETS", "PREMATCH", "JEUX"):
    st.session_state["onglet_actif"] = "LIVE"
ong = st.session_state["onglet_actif"]

st.markdown('<div class="nav-marker"></div>', unsafe_allow_html=True)
n1, n2, n3, n4 = st.columns(4)
if n1.button(f"①  DIRECT & RADAR LIVE\n🌲+++ ({nb_ppp_top}) • 🌿++ ({nb_pp_top})", key="nav_lv", type="primary" if ong == "LIVE" else "secondary", use_container_width=True):
    st.session_state["onglet_actif"] = "LIVE"; st.rerun()
if n2.button(f"②  TICKETS COMBINÉS\n🎟️ Paliers >5 • >10 • >20 • >50", key="nav_tk", type="primary" if ong == "TICKETS" else "secondary", use_container_width=True):
    st.session_state["onglet_actif"] = "TICKETS"; st.rerun()
if n3.button(f"③  MATCHS & COMPOS AUTO\n📋 {len(analyses_jour)}/{len(affiches_jour_auto)} audité(s) • 🟢 {nb_compos_h60} H-60", key="nav_pm", type="primary" if ong == "PREMATCH" else "secondary", use_container_width=True):
    st.session_state["onglet_actif"] = "PREMATCH"; st.rerun()
if n4.button(f"④  JEUX DU JOUR\n✅ {nb_jeux_jour} ticket(s) coché(s)", key="nav_jx", type="primary" if ong == "JEUX" else "secondary", use_container_width=True):
    st.session_state["onglet_actif"] = "JEUX"; st.rerun()


# =====================================================================
# ONGLET 1 : DIRECT & RADAR LIVE EXPERT (3 BOUTONS COLORÉS)
# =====================================================================
if ong == "LIVE":
    st.markdown(
        '<div class="action-guide action-guide-ok"><span>👉 <strong>Radar Live Expert :</strong> '
        '<strong>🌲 +++ Vert foncé</strong> (Siège / Bombardement ≥ 93.0) • '
        '<strong>🌿 ++ Vert clair</strong> (Favori mené / Rouge • Cote remontée ≥ 2.30). '
        'Maintien 15 min • Trié du plus récent au moins récent.</span></div>',
        unsafe_allow_html=True,
    )

    c_l1, c_l2 = st.columns([1.6, 1.0])
    with c_l1:
        if st.button("🔄 Actualiser Live & Championnats maintenant", type="primary", use_container_width=True):
            with st.spinner("Synchronisation complète..."):
                executer_pilote_automatique_global(
                    date_active, ligues_choisies, api_key, modele_ia, audit_auto_actif, odds_api_key, max_audits_cycle=5
                )
            st.rerun()
    with c_l2:
        if st.button("🔔 Tester alarme + Push Android", use_container_width=True):
            jouer_sonnerie_alerte_pc()
            if ntfy_topic:
                envoyer_notification_android_ntfy(ntfy_topic, "Test Buteur_Quant Pro", "Les notifications push Android fonctionnent parfaitement !")
                st.toast("Notification test envoyée sur ton Android !")

    live_act = {k: v for k, v in charger_live().items() if v.get("date") == date_active and v.get("competition") in filtre_ligues_set}
    alertes_all = filtrer_alertes_2_radars_live(charger_live(), date_active, ligues_choisies)
    nb_ppp = sum(1 for a in alertes_all if a.get("radar_tier") == "+++")
    nb_pp = sum(1 for a in alertes_all if a.get("radar_tier") == "++")

    if st.session_state.get("filtre_radar_tier") not in ("ALL", "+++", "++"):
        st.session_state["filtre_radar_tier"] = "ALL"

    st.markdown('<div class="radar-filter-marker"></div>', unsafe_allow_html=True)
    fb1, fb2, fb3 = st.columns(3)
    if fb1.button(f"📡 TOUTES LES ALERTES ({len(alertes_all)})", key="f_rad_all", use_container_width=True):
        st.session_state["filtre_radar_tier"] = "ALL"; st.rerun()
    if fb2.button(f"🌲 +++ VERT FONCÉ — SIÈGE ({nb_ppp})", key="f_rad_ppp", use_container_width=True):
        st.session_state["filtre_radar_tier"] = "+++"; st.rerun()
    if fb3.button(f"🌿 ++ VERT CLAIR — FAVORI MENÉ ({nb_pp})", key="f_rad_pp", use_container_width=True):
        st.session_state["filtre_radar_tier"] = "++"; st.rerun()

    filtre_cur = st.session_state["filtre_radar_tier"]
    opps_filtrees = alertes_all if filtre_cur == "ALL" else [a for a in alertes_all if a.get("radar_tier") == filtre_cur]
    jeux_mem_live = charger_jeux_joues()

    if not opps_filtrees:
        st.markdown(
            '<div class="live-radar-empty">'
            '<div style="font-size:1.08rem;font-weight:900;color:#ffffff;margin-bottom:0.30rem;">📡 Radar Live Expert en veille active</div>'
            '<div>Aucune faille de cote détectée à cette seconde sur tes championnats sélectionnés.</div>'
            '</div>',
            unsafe_allow_html=True,
        )
    else:
        render_section(
            f"Alertes Live Actives ({len(opps_filtrees)}) — Plus récente en haut",
            "Tri chronologique strict • Effacement automatique dès que l'opportunité expire",
            "#10b981",
        )

        for cu in opps_filtrees:
            tier = cu.get("radar_tier", "++")
            if tier == "+++":
                card_cls = "live-alert-ppp"
                tier_badge = '<span class="badge-tier-ppp">🌲 +++ SIÈGE &amp; BOMBARDEMENT</span>'
                mkt_cls = "live-market-ppp"
                hex_jeu = "#10b981"
                titre_jeu = f"🌲 +++ Siège Live ({cu['minute']}') • {cu['match']}"
            else:
                card_cls = "live-alert-pp"
                tier_badge = '<span class="badge-tier-pp">🌿 ++ CONTRE-PIED / FAVORI MENÉ</span>'
                mkt_cls = "live-market-pp"
                hex_jeu = "#4ade80"
                titre_jeu = f"🌿 ++ Contre-Pied Live ({cu['minute']}') • {cu['match']}"

            age_badge = f'<span class="badge-age-alert">{_esc(cu.get("age_label", ""))}</span>'

            st.markdown(
                f'<div class="{card_cls}">'
                f'<div class="live-match-strip">'
                f'<div><span class="live-comp-badge">{_esc(cu["competition"])}</span>'
                f'<span class="live-match-name">⚽ {_esc(cu["match"])}</span></div>'
                f'<div style="display:flex;align-items:center;gap:0.50rem;flex-wrap:wrap;">'
                f'{age_badge}'
                f'<span class="live-clock-badge">⏱️ {cu["minute"]}\' • SCORE {cu["score_match"]}</span>'
                f'{tier_badge}'
                f'</div></div>'
                f'<div class="live-player-row">'
                f'<div><span class="live-player-name">{_esc(cu["Joueur"])}</span>'
                f'<span class="live-team-sub">({_esc(cu["Équipe"])})</span></div>'
                f'<span class="{mkt_cls}">{_esc(cu["marche_conseille"])} • Score {cu["Score Live"]}/100 • Cote ~{cu["Cote Buteur Live"]:.2f}</span>'
                f'</div>'
                f'<div class="live-proofs-box">'
                f'<strong>Preuves terrain vérifiées ({len(cu["preuves_ultra"])}) :</strong> {_esc("  •  ".join(cu["preuves_ultra"]))}'
                f'</div></div>',
                unsafe_allow_html=True,
            )
            m_cons = str(cu.get("marche_conseille", ""))
            m_type_live = "PASSEUR" if "PASSEUR" in m_cons and "DÉCISIF" not in m_cons else ("DECISIF" if "DÉCISIF" in m_cons else "BUTEUR")
            id_jeu_lv = f"LIVE|{date_active}|{cu['match']}|{cu['Joueur']}|{m_type_live}"
            deja_coche_lv = id_jeu_lv in jeux_mem_live
            coche_lv = st.checkbox(f"✅ [{tier}] Je joue cette opportunité ({cu['Joueur']} — {cu['match']}) → ④ JEUX DU JOUR", value=deja_coche_lv, key=f"chk_lv_{id_jeu_lv}")
            if coche_lv != deja_coche_lv:
                basculer_jeu_joue(id_jeu_lv, coche_lv, {
                    "id": id_jeu_lv, "type_jeu": "OPPORTUNITE_LIVE", "date": date_active,
                    "titre": titre_jeu,
                    "cote_totale": float(cu.get("Cote Buteur Live") or 2.10),
                    "badge_bg": hex_jeu,
                    "legs": [{
                        "cle": f"{date_active}|{cu['match']}|{cu['Joueur']}|{m_type_live}",
                        "marche_type": m_type_live,
                        "date": date_active,
                        "heure": f"Live {cu['minute']}'",
                        "match": cu["match"],
                        "joueur": cu["Joueur"],
                        "equipe": cu["Équipe"],
                        "compo_ok": True,
                        "score": float(cu.get("Score Live", 90.0)),
                        "cote": float(cu.get("Cote Buteur Live") or 2.10),
                        "edge_pct": 0.0,
                        "match_over": bool(cu.get("Match Ouvert", False)),
                        "pen_taker": bool(cu.get("Penalty Taker", False)),
                        "cpa_taker": False,
                    }],
                })
                st.rerun()

    # ENCADRÉS DES MATCHS EN COURS
    matchs_en_cours = []
    for k_lv, lv in live_act.items():
        st_c, _ = determiner_statut_match_auto(lv.get("date", date_active), lv.get("heure", ""), lv)
        if st_c == "EN_COURS" and not lv.get("termine"):
            matchs_en_cours.append(lv)

    matchs_en_cours.sort(key=lambda x: (str(x.get("heure") or "99:99"), str(x.get("match") or "")))

    render_section(
        f"🔴 Matchs en Direct ({len(matchs_en_cours)} en cours)",
        "Uniquement sur tes championnats sélectionnés • Score, minute & cibles live",
        "#ef4444",
    )

    if not matchs_en_cours:
        st.info("Aucun match de tes championnats sélectionnés n'est actuellement en cours de jeu.")
    else:
        cols_live = st.columns(2)
        for idx_m, lv_m in enumerate(matchs_en_cours):
            with cols_live[idx_m % 2]:
                h_ko = str(lv_m.get("heure") or "--:--")
                min_m = int(lv_m.get("minute", 0))
                sd_m = int(lv_m.get("score_dom", 0))
                se_m = int(lv_m.get("score_ext", 0))
                min_txt = f"{min_m}'" if min_m > 0 else "En cours"

                buteurs_list = list(lv_m.get("buteurs_live_liste") or [])
                if not buteurs_list:
                    for jl in lv_m.get("classement_live", []):
                        b_cnt = int(jl.get("Buts Live", 0))
                        p_cnt = int(jl.get("Passes D Live", 0))
                        if b_cnt >= 1:
                            buteurs_list.append(f"⚽ {jl['Joueur']} ({b_cnt})")
                        if p_cnt >= 1:
                            buteurs_list.append(f"🅰️ {jl['Joueur']} ({p_cnt} passe)")

                scorers_html = ""
                if buteurs_list:
                    scorers_html = f'<div class="ongoing-scorers-bar">Buteurs &amp; Passeurs : {_esc("  •  ".join(buteurs_list))}</div>'

                joueurs_lines_html = ""
                joueurs_titulaires_live = [
                    x for x in lv_m.get("classement_live", [])
                    if not any(k in str(x.get("Contexte", "")).upper() for k in ("BANC", "ABSENT"))
                ] or lv_m.get("classement_live", [])
                for jl in joueurs_titulaires_live[:4]:
                    b_cnt = int(jl.get("Buts Live", 0))
                    p_cnt = int(jl.get("Passes D Live", 0))
                    t_cad = int(jl.get("Tirs Cadrés", 0))
                    evol = float(jl.get("Évolution", 0.0))
                    evol_txt = f" ({evol:+.1f})" if evol != 0 else ""

                    hit_cls = "ongoing-player-line ongoing-player-hit" if (b_cnt >= 1 or p_cnt >= 1) else "ongoing-player-line"
                    badges_j = ""
                    if b_cnt >= 1:
                        badges_j += f' <span class="leg-hit-badge">⚽ {b_cnt} BUT</span>'
                    if p_cnt >= 1:
                        badges_j += f' <span class="leg-hit-badge">🅰️ {p_cnt} PASSE</span>'
                    if t_cad >= 1:
                        badges_j += f' <span class="leg-live-badge">🎯 {t_cad} cadré(s)</span>'

                    joueurs_lines_html += (
                        f'<div class="{hit_cls}">'
                        f'<div><strong>{_esc(jl["Joueur"])}</strong> <span style="color:#94a3b8;font-size:0.78rem;">({_esc(jl["Équipe"])})</span>{badges_j}</div>'
                        f'<div style="font-weight:900;color:#38bdf8;">Live {jl["Score Live"]}{evol_txt} • <span style="color:#fbbf24;">@{jl["Cote Buteur Live"]:.2f}</span></div>'
                        f'</div>'
                    )

                st.markdown(
                    f'<div class="ongoing-card">'
                    f'<div class="ongoing-hdr">'
                    f'<div><span class="ongoing-ko">🕒 {_esc(h_ko)}</span><span class="live-comp-badge">{_esc(lv_m.get("competition", ""))}</span><br>'
                    f'<div class="ongoing-teams" style="margin-top:0.35rem;">{_esc(lv_m["match"])}</div></div>'
                    f'<div class="ongoing-score-box"><span class="ongoing-score">{sd_m} — {se_m}</span><span class="ongoing-min">🔴 {min_txt}</span></div>'
                    f'</div>'
                    f'{scorers_html}'
                    f'{joueurs_lines_html}'
                    f'</div>',
                    unsafe_allow_html=True,
                )


# =====================================================================
# ONGLET 2 : TICKETS COMBINÉS AUTOMATISÉS
# =====================================================================
elif ong == "TICKETS":
    st.markdown(
        '<div class="action-guide action-guide-gold"><span>👉 <strong>Tickets Combinés Automatisés :</strong> Générés automatiquement à partir de tes championnats sélectionnés. Coche <strong>✅ Je joue ce ticket</strong> pour l\'envoyer dans <strong>④ JEUX DU JOUR</strong>.</span></div>',
        unsafe_allow_html=True,
    )

    f1, f2 = st.columns([1.8, 1.2])
    with f1:
        vagues_dispo = ["Toutes les vagues"] + sorted(list({determiner_vague_horaire(v.get("heure", ""))[1] for v in analyses_jour.values()}))
        vague_auto_def = detecter_vague_actuelle_auto(vagues_dispo)
        idx_vague_def = vagues_dispo.index(vague_auto_def) if vague_auto_def in vagues_dispo else 0
        vague_sel = st.selectbox("Vague horaire (détection auto selon l'heure) :", options=vagues_dispo, index=idx_vague_def)
    with f2:
        st.write("")
        h60_only = st.toggle("🟢 Compos officielles H-60 uniquement (Recommandé)", value=True)

    joueurs_pool, opts_legs = collecter_pool_mixte_combis(analyses_jour, seuil_min=75.0, vague_filtre=vague_sel, compos_h60_uniquement=h60_only)

    if not opts_legs:
        if h60_only:
            st.info(
                f"⏳ **En attente des compositions officielles H-60** pour **{vague_sel}** ({nb_compos_h60}/{len(analyses_jour)} match(s) H-60 verrouillé(s) sur tes championnats). "
                "Dès que les 11 titulaires officiels tombent sur ESPN (~60 min avant le match), les tickets apparaissent ici automatiquement."
            )
        else:
            st.warning("Aucun joueur éligible (Score ≥ 75, temps de jeu ≥ 75 min, match non fermé, EV ≥ -3%) pour cette vague.")
    else:
        with st.expander("✏️ Ajuster rapidement une cote bookmaker (Buteur / Passeur / Décisif)", expanded=False):
            cotes_cur = charger_cotes_combis()
            for jp in joueurs_pool[:12]:
                cc1, cc2, cc3, cc4 = st.columns([2.2, 1.0, 1.0, 1.0])
                tag_o = " 🔥" if jp.get("match_over") else ""
                tag_p = " 🎯PEN" if jp.get("pen_taker") else ""
                cc1.markdown(f"**{jp['joueur']}** ({jp['match']}){tag_o}{tag_p}")
                nb = cc2.number_input("Buteur", value=float(jp["cote_buteur"] or 2.20), step=0.05, key=f"cb_{jp['cle']}")
                np_c = cc3.number_input("Passeur", value=float(jp["cote_passeur"] or 3.50), step=0.05, key=f"cp_{jp['cle']}")
                nd = cc4.number_input("Décisif", value=float(jp["cote_decisif"] or 1.65), step=0.05, key=f"cd_{jp['cle']}")
                cotes_cur[jp["cle"]] = {"buteur": nb, "passeur": np_c, "decisif": nd}
            if st.button("💾 Appliquer les cotes modifiées", type="primary"):
                sauvegarder_cotes_combis(cotes_cur)
                st.rerun()

        res_combis = construire_combis_avant_match(opts_legs)
        trouves = [x for x in res_combis if x.get("trouve")]
        jeux_mem_actuels = charger_jeux_joues()

        if trouves:
            safest = next((x for x in trouves if x.get("plus_sur")), trouves[0])
            tk_s = safest["ticket"]
            badge_ko_s = _badge_horaire_ticket(tk_s)
            legs_s_html, nb_g_s, _ = _render_legs_html_ticket(tk_s["legs"], "#34d399", live_jour)
            suivi_s_badge = f'<span class="leg-hit-badge">🏆 {nb_g_s}/{len(tk_s["legs"])} VALIDÉ(S)</span>' if nb_g_s > 0 else ""

            render_section(
                "🛡️ Ticket le Plus Sûr (Plus Haute Probabilité Réelle de Passer)",
                f"Score moyen {tk_s['score_moy']}/100 • Minimum {tk_s['score_min_leg']}/100 • {tk_s['nb_matchs_over']}/{tk_s['k']} match(s) ouvert(s)",
                "#10b981",
            )
            st.markdown(
                f'<div class="combi-card combi-card-safest"><div class="combi-hdr">'
                f'<div class="combi-title">🛡️ {_esc(safest["palier"]["titre"])}'
                f'<span class="safest-crown">PROBA MAX DE PASSER ({tk_s["proba_reussite_pct"]:.1f}%)</span>'
                f'{badge_ko_s}{suivi_s_badge}</div>'
                f'<div class="combi-odds" style="background:#34d399;color:#04130d;">Cote {tk_s["cote_totale"]:.2f}</div>'
                f'</div>{legs_s_html}</div>',
                unsafe_allow_html=True,
            )
            id_jeu_s = f"TICKET|{date_active}|{'_'.join(sorted(tk_s['sig']))}"
            deja_coche_s = id_jeu_s in jeux_mem_actuels
            coche_s = st.checkbox("✅ Je joue ce ticket (ajouter à ④ JEUX DU JOUR)", value=deja_coche_s, key=f"chk_safest_{id_jeu_s}")
            if coche_s != deja_coche_s:
                basculer_jeu_joue(id_jeu_s, coche_s, {
                    "id": id_jeu_s, "type_jeu": "TICKET", "date": date_active,
                    "titre": f"🛡️ {safest['palier']['titre']} (Ticket le Plus Sûr)",
                    "cote_totale": float(tk_s["cote_totale"]),
                    "badge_bg": "#34d399",
                    "legs": _serialiser_legs_pour_jeu(tk_s["legs"]),
                })
                st.rerun()

        render_section("Les 4 Paliers de Tickets Combinés", "Coche les tickets joués pour les suivre en direct dans ④ JEUX DU JOUR", "#38bdf8")
        cols_p = st.columns(2)
        for idx, item in enumerate(res_combis):
            pal = item["palier"]
            with cols_p[idx % 2]:
                if not item.get("trouve"):
                    st.info(f"**{pal['titre']}** : {item.get('motif', 'Indisponible')}")
                    continue
                tk = item["ticket"]
                badge_ko = _badge_horaire_ticket(tk)
                legs_html, nb_gagnes_tk, a_un_perdu_tk = _render_legs_html_ticket(tk["legs"], pal["badge_bg"], live_jour)

                couronne_html = ""
                if item.get("plus_sur"):
                    couronne_html += f'<span class="safest-crown">🛡️ LE PLUS SÛR ({tk["proba_reussite_pct"]:.1f}%)</span>'
                if item.get("recommande"):
                    couronne_html += '<span class="ev-crown">⭐ TOP EV</span>'

                card_tk_cls = "combi-card combi-card-won" if (nb_gagnes_tk == len(tk["legs"]) and len(tk["legs"]) > 0) else ("combi-card combi-card-safest" if item.get("plus_sur") else "combi-card")
                suivi_tk_badge = ""
                if nb_gagnes_tk > 0 and not a_un_perdu_tk:
                    suivi_tk_badge = f'<span class="leg-hit-badge">🏆 {nb_gagnes_tk}/{len(tk["legs"])} VALIDÉ(S)</span>'

                st.markdown(
                    f'<div class="{card_tk_cls}"><div class="combi-hdr"><div class="combi-title">{_esc(pal["titre"])}{couronne_html}{badge_ko}{suivi_tk_badge}</div>'
                    f'<div class="combi-odds" style="background:{pal["badge_bg"]};color:#050810;">Cote {tk["cote_totale"]:.2f}</div></div>'
                    f'{legs_html}</div>',
                    unsafe_allow_html=True,
                )
                id_jeu_p = f"TICKET|{date_active}|{'_'.join(sorted(tk['sig']))}"
                deja_coche_p = id_jeu_p in jeux_mem_actuels
                coche_p = st.checkbox("✅ Je joue ce ticket (→ ④ JEUX DU JOUR)", value=deja_coche_p, key=f"chk_pal_{pal['id']}_{id_jeu_p}")
                if coche_p != deja_coche_p:
                    basculer_jeu_joue(id_jeu_p, coche_p, {
                        "id": id_jeu_p, "type_jeu": "TICKET", "date": date_active,
                        "titre": pal["titre"],
                        "cote_totale": float(tk["cote_totale"]),
                        "badge_bg": pal["badge_bg"],
                        "legs": _serialiser_legs_pour_jeu(tk["legs"]),
                    })
                    st.rerun()


# =====================================================================
# ONGLET 3 : MATCHS & COMPOS H-60 AUTOMATISÉS
# =====================================================================
elif ong == "PREMATCH":
    affiches_dispo = affiches_jour_auto or []
    a_auditer = [a for a in affiches_dispo if f"{date_active}|{a['match']}" not in analyses_jour]

    st.markdown(
        f'<div class="action-guide action-guide-ok"><span>🤖 <strong>Chargement &amp; Audit Automatisés :</strong> '
        f'Les matchs de tes <strong>{len(ligues_choisies)} championnat(s) sélectionné(s)</strong> se chargent, s\'auditent et verrouillent leurs compos H-60 automatiquement. '
        f'({len(analyses_jour)}/{len(affiches_dispo)} audité(s)).</span></div>',
        unsafe_allow_html=True,
    )

    c_scan, c_aud, c_h60 = st.columns([1.2, 1.4, 1.3])
    with c_scan:
        if st.button(f"🔄 Forcer recharge matchs ({date_active})", key="btn_scan_espn", use_container_width=True):
            try:
                dt_c = datetime.strptime(date_active, "%d/%m/%Y").date()
            except Exception:
                dt_c = date.today()
            with st.spinner("Chargement des championnats choisis..."):
                affiches = recuperer_affiches_jour_espn(dt_c, ligues_choisies)
            cache_key_aff = f"aff_auto_{date_active}_{'_'.join(sorted(ligues_choisies))}"
            st.session_state[cache_key_aff] = affiches
            st.session_state[f"{cache_key_aff}_ts"] = time.time()
            st.session_state["affiches_auto_jour"] = affiches
            st.rerun()

    with c_aud:
        if st.button(f"⚡ Auditer le reste ({len(a_auditer)} en attente)", key="btn_auditer_lot", type="primary" if a_auditer else "secondary", disabled=(not a_auditer), use_container_width=True):
            cli = get_gemini_client(api_key)
            if not cli:
                st.error("Renseigne ta clé API Gemini dans la barre latérale (ou Secrets Streamlit Cloud).")
            else:
                bar = st.progress(0.0)
                txt_aud = st.empty()
                lot = a_auditer[:8]
                for idx, af in enumerate(lot, 1):
                    txt_aud.info(f"Audit IA en cours ({idx}/{len(lot)}) : **{af['match']}**...")
                    try:
                        res_a = executer_audit_ia_match(cli, modele_ia, af["match"], af["competition"], date_active, af.get("heure", ""))
                        sauvegarder_analyse(f"{date_active}|{af['match']}", res_a)
                    except Exception as e:
                        st.warning(f"Erreur sur {af['match']} : {e}")
                    bar.progress(idx / len(lot))
                st.rerun()

    with c_h60:
        if st.button("🟢 Forcer sync H-60 maintenant (0 €)", key="btn_verif_h60_lot", disabled=(not analyses_jour), use_container_width=True):
            with st.spinner("Synchronisation H-60 & Live..."):
                bouge, _ = executer_pilote_automatique_global(
                    date_active, ligues_choisies, api_key, modele_ia, False, odds_api_key
                )
            if bouge:
                st.success("Compositions officielles et direct synchronisés !")
                st.rerun()
            else:
                st.info("Déjà à jour.")

    if affiches_dispo:
        render_section(f"Matchs du {date_active} — Championnats choisis", f"{len(a_auditer)} en attente • {len(affiches_dispo) - len(a_auditer)} audité(s)", "#34d399")
        df_aff = pd.DataFrame([
            {
                "Heure": a.get("heure") or "--:--",
                "Compétition": a.get("competition", ""),
                "Affiche": a.get("match", ""),
                "Statut": "✅ Audité" if f"{date_active}|{a['match']}" in analyses_jour else "⏳ Audit auto en file",
            }
            for a in affiches_dispo
        ])
        st.dataframe(df_aff, use_container_width=True, hide_index=True)

    with st.expander("➕ Analyser manuellement un match hors liste"):
        cm1, cm2, cm3, cm4 = st.columns([2.0, 1.3, 0.9, 1.0])
        m_man = cm1.text_input("Affiche :", placeholder="PSG - Marseille")
        c_man = cm2.text_input("Compétition :", value="Ligue 1")
        h_man = cm3.text_input("Heure :", value="21:00")
        with cm4:
            st.write("")
            if st.button("Auditer", key="btn_man_audit", type="primary", use_container_width=True) and m_man.strip():
                cli = get_gemini_client(api_key)
                if cli:
                    with st.spinner("Analyse IA en cours..."):
                        res_m = executer_audit_ia_match(cli, modele_ia, m_man.strip(), c_man.strip(), date_active, h_man.strip())
                        sauvegarder_analyse(f"{date_active}|{m_man.strip()}", res_m)
                    st.rerun()

    if analyses_jour:
        render_section("Résultats des matchs audités", f"{len(analyses_jour)} affiche(s) analysée(s)", "#38bdf8")
        cle_sel = st.selectbox(
            "Consulter l'analyse d'un match :",
            options=list(analyses_jour.keys()),
            format_func=lambda k: f"{analyses_jour[k].get('heure', '')} • {analyses_jour[k]['match']} ({'🟢 Compo H-60 OK' if analyses_jour[k]['resultat'].get('mode_h60') else '⏳ Attente H-60 auto'})",
        )
        v_cur = analyses_jour[cle_sel]
        res_cur = v_cur["resultat"]
        ctx_cur = v_cur.get("contexte_match") or {}
        st_m_code, st_m_lbl = determiner_statut_match_auto(v_cur["date"], v_cur.get("heure", ""), live_jour.get(cle_sel))
        tag_over = " • 🔥 MATCH OUVERT (Over)" if ctx_cur.get("match_ouvert_over") else (" • 🛡️ Match Fermé (Under)" if ctx_cur.get("match_ferme_under") else "")

        st.markdown(
            f'<div class="match-banner"><div class="match-banner-title">{_esc(v_cur["match"])} — {_esc(st_m_lbl)}</div>'
            f'<div class="match-banner-sub">{_esc(v_cur["competition"])} • {v_cur.get("heure", "")} • '
            f'{"🟢 Compositions officielles confirmées" if res_cur.get("mode_h60") else "⏳ Compositions probables (mise à jour auto H-60)"}{tag_over}</div></div>',
            unsafe_allow_html=True,
        )

        df_j = pd.DataFrame(res_cur.get("classement_complet", []))
        if not df_j.empty:
            cols_aff = [c for c in ["Rang", "Joueur", "Équipe", "Statut Compo", "Score Buteur", "Score Décisif", "Cote Buteur", "Contexte"] if c in df_j.columns]
            st.dataframe(df_j[cols_aff], use_container_width=True, hide_index=True)

        cb1, cb2 = st.columns(2)
        with cb1:
            if st.button("🔄 Actualiser la compo officielle H-60 (IA Web)", key="btn_h60_one", use_container_width=True):
                cli = get_gemini_client(api_key)
                if cli:
                    with st.spinner("Vérification compo officielle..."):
                        verd = verifier_compos_web_gemini(cli, modele_ia, v_cur["match"], v_cur["competition"], v_cur["date"], v_cur.get("heure", ""))
                        if verd.get("compos_publiees"):
                            v_maj = appliquer_verdict_compos_sur_analyse(v_cur, verd)
                            sauvegarder_analyse(cle_sel, v_maj)
                            st.success("Compo officielle appliquée !")
                            st.rerun()
                        else:
                            st.info("Compo officielle pas encore publiée.")
        with cb2:
            if st.button("📡 Envoyer ce match vers le Direct Live", key="btn_send_live", type="primary", use_container_width=True):
                lv_new = recalculer_live_complet(v_cur, live_jour.get(cle_sel), odds_api_key=odds_api_key)
                sauvegarder_live(cle_sel, lv_new)
                st.session_state["onglet_actif"] = "LIVE"
                st.rerun()


# =====================================================================
# ONGLET 4 : JEUX DU JOUR
# =====================================================================
elif ong == "JEUX":
    st.markdown(
        '<div class="action-guide action-guide-ok"><span>👉 <strong>Mes Jeux du Jour :</strong> Retrouve ici uniquement les tickets et opportunités live que tu as cochés. Chaque jeu passe automatiquement en <strong>🏆 GAGNANT</strong>, <strong>🔴 EN COURS</strong> ou <strong>❌ PERDANT</strong>.</span></div>',
        unsafe_allow_html=True,
    )

    jeux_actuels = {k: v for k, v in charger_jeux_joues().items() if v.get("date") == date_active}
    if not jeux_actuels:
        st.info(
            "Aucun jeu coché pour aujourd'hui. Va dans **① DIRECT & RADAR LIVE** ou **② TICKETS COMBINÉS** "
            "et coche la case **✅ Je joue ce ticket** à côté des paris que tu engages."
        )
    else:
        evals_jeux = []
        nb_g, nb_ec, nb_p = 0, 0, 0
        for j_id, j_obj in jeux_actuels.items():
            st_glob, n_ok, n_tot = _evaluer_statut_global_jeu(j_obj, live_jour)
            if st_glob == "GAGNANT":
                nb_g += 1
            elif st_glob == "PERDANT":
                nb_p += 1
            else:
                nb_ec += 1
            evals_jeux.append((j_id, j_obj, st_glob, n_ok, n_tot))

        k1, k2, k3, k4 = st.columns(4)
        k1.markdown(f'<div class="kpi-mini"><div class="kpi-mini-lbl">Total Joués</div><div class="kpi-mini-val">{len(evals_jeux)}</div></div>', unsafe_allow_html=True)
        k2.markdown(f'<div class="kpi-mini"><div class="kpi-mini-lbl">🏆 Gagnants</div><div class="kpi-mini-val" style="color:#34d399;">{nb_g}</div></div>', unsafe_allow_html=True)
        k3.markdown(f'<div class="kpi-mini"><div class="kpi-mini-lbl">🔴 En Cours</div><div class="kpi-mini-val" style="color:#fbbf24;">{nb_ec}</div></div>', unsafe_allow_html=True)
        k4.markdown(f'<div class="kpi-mini"><div class="kpi-mini-lbl">❌ Perdants</div><div class="kpi-mini-val" style="color:#f87171;">{nb_p}</div></div>', unsafe_allow_html=True)

        c_j1, c_j2 = st.columns([2.2, 1.0])
        with c_j1:
            if st.button("🔄 Actualiser les scores en direct maintenant", type="primary", use_container_width=True):
                with st.spinner("Actualisation du direct..."):
                    executer_pilote_automatique_global(
                        date_active, ligues_choisies, api_key, modele_ia, False, odds_api_key
                    )
                st.rerun()
        with c_j2:
            if st.button("🗑️ Vider les jeux du jour", use_container_width=True):
                tous_j = charger_jeux_joues()
                restants = {k: v for k, v in tous_j.items() if v.get("date") != date_active}
                sauver_json(FICHIER_JEUX_JOUES, restants)
                st.rerun()

        render_section(f"Mes Paris Engagés — {date_active}", "Suivi automatique en direct (Gagnant / En cours / Perdant)", "#34d399")

        ordre_st = {"EN_COURS": 0, "GAGNANT": 1, "PERDANT": 2}
        evals_jeux.sort(key=lambda x: ordre_st.get(x[2], 9))

        cols_j = st.columns(2)
        for idx_j, (j_id, j_obj, st_glob, n_ok, n_tot) in enumerate(evals_jeux):
            with cols_j[idx_j % 2]:
                if st_glob == "GAGNANT":
                    card_cls = "combi-card combi-card-won"
                    pill_st = f'<span class="st-pill-gagnant">🏆 GAGNANT ({n_ok}/{n_tot})</span>'
                    bg_cote = "#34d399"
                elif st_glob == "PERDANT":
                    card_cls = "combi-card combi-card-lost"
                    pill_st = f'<span class="st-pill-perdant">❌ PERDANT ({n_ok}/{n_tot})</span>'
                    bg_cote = "#f87171"
                else:
                    card_cls = "combi-card combi-card-live"
                    pill_st = f'<span class="st-pill-encours">🔴 EN COURS ({n_ok}/{n_tot})</span>'
                    bg_cote = j_obj.get("badge_bg") or "#fbbf24"

                legs_j_html, _, _ = _render_legs_html_ticket(j_obj.get("legs") or [], bg_cote, live_jour)
                ajout_txt = f" • Coché à {j_obj['ajoute_a']}" if j_obj.get("ajoute_a") else ""

                st.markdown(
                    f'<div class="{card_cls}"><div class="combi-hdr">'
                    f'<div class="combi-title">{_esc(j_obj.get("titre", "Mon Jeu"))}{pill_st}<br>'
                    f'<span style="font-size:0.74rem;color:#94a3b8;font-weight:600;">{_esc(ajout_txt)}</span></div>'
                    f'<div class="combi-odds" style="background:{bg_cote};color:#050810;">Cote {float(j_obj.get("cote_totale", 1.0)):.2f}</div>'
                    f'</div>{legs_j_html}</div>',
                    unsafe_allow_html=True,
                )
                if st.button("❌ Retirer de mes jeux", key=f"del_jeu_{idx_j}_{j_id}", use_container_width=True):
                    basculer_jeu_joue(j_id, False)
                    st.rerun()


# =====================================================================
# 7. PILOTE AUTOMATIQUE 45s + PUSH ANDROID NTFY SUR TOUS LES ONGLETS
# =====================================================================
verifier_et_sonner_opportunites_partout(date_active, ligues_choisies, ntfy_topic)

if pilote_auto_actif and hasattr(st, "fragment"):
    @st.fragment(run_every="45s")
    def _frag_pilote_auto_global():
        bouge, _ = executer_pilote_automatique_global(
            date_active, ligues_choisies, api_key, modele_ia, audit_auto_actif, odds_api_key, max_audits_cycle=2
        )
        verifier_et_sonner_opportunites_partout(date_active, ligues_choisies, ntfy_topic)
        if bouge:
            st.rerun()
    _frag_pilote_auto_global()
