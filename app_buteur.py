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

import pandas as pd
import streamlit as st
import streamlit.components.v1 as components
from google import genai
from google.genai import types

import moteur_buteur as mb

BASE_DIR = os.path.dirname(os.path.abspath(__file__))


def maintenant_fr() -> datetime:
    return mb.maintenant_fr()


def _esc(val) -> str:
    return html.escape(str(val if val is not None else ""))


def _cle_tri_date(date_str: str) -> datetime:
    try:
        return datetime.strptime(str(date_str).strip(), "%d/%m/%Y")
    except Exception:
        return datetime.min


LIGUES_ESPN_BUTEUR = mb.LIGUES_ESPN_BUTEUR
TOUS_NOMS_LIGUES = mb.TOUS_NOMS_LIGUES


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


# =====================================================================
# 1. CONFIGURATION PAGE & DESIGN MOBILE / DESKTOP (MISSION 7)
# =====================================================================
st.set_page_config(page_title="Buteur_Quant Pro", page_icon="⚽", layout="wide", initial_sidebar_state="collapsed")

st.markdown("""
<style>
    .stApp { background: linear-gradient(180deg, #090f1d 0%, #050811 100%); color: #f8fafc; font-family: "Inter", "Segoe UI", system-ui, sans-serif; }
    footer, #MainMenu, .stDeployButton { visibility: hidden; display: none !important; }
    header[data-testid="stHeader"] { background: rgba(5, 8, 17, 0.7) !important; backdrop-filter: blur(8px); }
    .block-container { padding-top: 1.0rem !important; padding-bottom: 2.5rem !important; max-width: 1420px; }
    section[data-testid="stSidebar"] { background: #0a1120 !important; border-right: 1px solid rgba(148, 163, 184, 0.14) !important; }
    section[data-testid="stSidebar"] .block-container { padding-top: 1.1rem !important; padding-bottom: 1.5rem !important; }

    .sidebar-header-box {
        background: linear-gradient(135deg, #111c33 0%, #0b1222 100%);
        border: 1px solid rgba(56, 189, 248, 0.30); border-left: 4px solid #38bdf8;
        border-radius: 12px; padding: 0.70rem 0.85rem; margin-bottom: 0.75rem;
    }
    .sidebar-header-title { font-size: 1.02rem; font-weight: 900; color: #ffffff; }
    .sidebar-header-sub { font-size: 0.75rem; color: #94a3b8; margin-top: 0.15rem; }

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
    section[data-testid="stSidebar"] div.stButton > button {
        min-height: 38px !important; padding: 0.36rem 0.60rem !important; font-size: 0.80rem !important;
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
        font-size: 0.90rem !important; font-weight: 800 !important; line-height: 1.30 !important; white-space: pre-line !important;
    }
    div[data-testid="stElementContainer"]:has(.nav-marker) + div[data-testid="stHorizontalBlock"] [data-testid="stColumn"]:nth-child(1) button[data-testid="stBaseButton-primary"] {
        background: linear-gradient(135deg, rgba(6, 95, 70, 0.65) 0%, rgba(15, 23, 42, 0.96) 100%) !important;
        border: 2px solid #10b981 !important; color: #ffffff !important;
    }
    div[data-testid="stElementContainer"]:has(.nav-marker) + div[data-testid="stHorizontalBlock"] [data-testid="stColumn"]:nth-child(2) button[data-testid="stBaseButton-primary"] {
        background: linear-gradient(135deg, rgba(245, 158, 11, 0.35) 0%, rgba(15, 23, 42, 0.96) 100%) !important;
        border: 2px solid #fbbf24 !important; color: #ffffff !important;
    }
    div[data-testid="stElementContainer"]:has(.nav-marker) + div[data-testid="stHorizontalBlock"] [data-testid="stColumn"]:nth-child(3) button[data-testid="stBaseButton-primary"] {
        background: linear-gradient(135deg, rgba(2, 132, 199, 0.38) 0%, rgba(15, 23, 42, 0.96) 100%) !important;
        border: 2px solid #38bdf8 !important; color: #ffffff !important;
    }
    div[data-testid="stElementContainer"]:has(.nav-marker) + div[data-testid="stHorizontalBlock"] [data-testid="stColumn"]:nth-child(4) button[data-testid="stBaseButton-primary"] {
        background: linear-gradient(135deg, rgba(16, 185, 129, 0.42) 0%, rgba(6, 78, 59, 0.92) 100%) !important;
        border: 2px solid #34d399 !important; color: #ffffff !important;
    }

    /* LES 3 BOUTONS COLORÉS DU RADAR LIVE */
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

    /* CARTES DES 2 RADARS LIVE */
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

    .badge-tier-ppp { font-size: 0.84rem; font-weight: 900; padding: 0.26rem 0.72rem; border-radius: 8px; background: #065f46; color: #ecfdf5; border: 1.5px solid #34d399; }
    .badge-tier-pp  { font-size: 0.84rem; font-weight: 900; padding: 0.26rem 0.72rem; border-radius: 8px; background: #4ade80; color: #04130a; border: 1.5px solid #bbf7d0; }
    .badge-age-alert { font-size: 0.78rem; font-weight: 800; padding: 0.24rem 0.64rem; border-radius: 8px; background: rgba(56, 189, 248, 0.16); color: #bae6fd; border: 1px solid rgba(56, 189, 248, 0.38); }

    .live-match-strip {
        display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 0.55rem;
        background: rgba(6, 11, 22, 0.88); border: 1px solid rgba(148, 163, 184, 0.28);
        border-radius: 10px; padding: 0.58rem 0.90rem; margin-bottom: 0.80rem;
    }
    .live-match-name { font-size: 1.16rem; font-weight: 900; color: #ffffff; }
    .live-comp-badge { font-size: 0.74rem; font-weight: 900; padding: 0.20rem 0.56rem; border-radius: 6px; background: rgba(56, 189, 248, 0.18); color: #38bdf8; border: 1px solid rgba(56, 189, 248, 0.42); margin-right: 0.45rem; text-transform: uppercase; }
    .live-clock-badge { font-size: 0.85rem; font-weight: 900; padding: 0.24rem 0.68rem; border-radius: 8px; background: rgba(239, 68, 68, 0.25); color: #fca5a5; border: 1px solid #ef4444; }
    .live-player-row { display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 0.55rem; margin-bottom: 0.58rem; }
    .live-player-name { font-size: 1.30rem; font-weight: 900; color: #ffffff; }
    .live-team-sub { font-size: 0.90rem; font-weight: 700; color: #cbd5e1; margin-left: 0.40rem; }
    .live-market-ppp { font-size: 0.90rem; font-weight: 900; padding: 0.34rem 0.86rem; border-radius: 8px; background: #10b981; color: #03150e; }
    .live-market-pp  { font-size: 0.90rem; font-weight: 900; padding: 0.34rem 0.86rem; border-radius: 8px; background: #4ade80; color: #04130a; }
    .live-proofs-box { background: rgba(15, 23, 42, 0.85); border: 1px solid rgba(148, 163, 184, 0.16); border-radius: 9px; padding: 0.62rem 0.85rem; font-size: 0.86rem; color: #f1f5f9; line-height: 1.5; }
    .live-radar-empty { background: #0f172a; border: 1px dashed rgba(148, 163, 184, 0.32); border-radius: 14px; padding: 1.25rem 1.1rem; text-align: center; color: #94a3b8; margin-bottom: 1rem; }

    .score-gauge-wrap { background: rgba(15, 23, 42, 0.9); border-radius: 999px; height: 7px; width: 100%; overflow: hidden; margin-bottom: 0.60rem; border: 1px solid rgba(148, 163, 184, 0.18); }
    .score-gauge-fill-ppp { background: linear-gradient(90deg, #10b981, #34d399); height: 100%; border-radius: 999px; }
    .score-gauge-fill-pp  { background: linear-gradient(90deg, #22c55e, #86efac); height: 100%; border-radius: 999px; }

    /* MATCHS EN COURS */
    .ongoing-card { background: linear-gradient(155deg, #111c33 0%, #0b1222 100%); border: 1px solid rgba(56, 189, 248, 0.32); border-left: 5px solid #ef4444; border-radius: 15px; padding: 1rem 1.15rem; margin-bottom: 0.95rem; }
    .ongoing-hdr { display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 0.5rem; padding-bottom: 0.6rem; margin-bottom: 0.65rem; border-bottom: 1px solid rgba(148, 163, 184, 0.16); }
    .ongoing-ko { font-size: 0.78rem; font-weight: 900; padding: 0.20rem 0.56rem; border-radius: 6px; background: #1e293b; color: #e2e8f0; border: 1px solid rgba(148, 163, 184, 0.28); margin-right: 0.45rem; }
    .ongoing-teams { font-size: 1.10rem; font-weight: 900; color: #ffffff; }
    .ongoing-score-box { display: flex; align-items: center; gap: 0.5rem; background: #060b16; border: 1px solid rgba(239, 68, 68, 0.55); border-radius: 9px; padding: 0.28rem 0.78rem; }
    .ongoing-score { font-size: 1.16rem; font-weight: 900; color: #ffffff; }
    .ongoing-min { font-size: 0.82rem; font-weight: 900; color: #fca5a5; }
    .ongoing-scorers-bar { background: rgba(16, 185, 129, 0.14); border: 1px solid rgba(52, 211, 153, 0.35); border-radius: 8px; padding: 0.45rem 0.75rem; margin-bottom: 0.65rem; font-size: 0.83rem; font-weight: 800; color: #6ee7b7; }
    .ongoing-player-line { display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 0.45rem; background: rgba(15, 23, 42, 0.82); border: 1px solid rgba(148, 163, 184, 0.14); border-radius: 8px; padding: 0.48rem 0.72rem; margin-bottom: 0.38rem; font-size: 0.84rem; }
    .ongoing-player-hit { background: rgba(6, 78, 59, 0.38) !important; border-color: #10b981 !important; }

    /* TICKETS & BILAN */
    .combi-card { background: #10182b; border: 1px solid rgba(148, 163, 184, 0.20); border-radius: 14px; padding: 1rem 1.15rem; margin-bottom: 0.55rem; }
    .combi-card-safest { border: 2.5px solid #10b981 !important; background: linear-gradient(155deg, rgba(6, 78, 59, 0.42) 0%, #0d1729 65%) !important; }
    .combi-card-won  { border: 2px solid #10b981 !important; background: linear-gradient(155deg, rgba(6, 95, 70, 0.48) 0%, #091815 65%) !important; }
    .combi-card-lost { border: 2px solid #ef4444 !important; background: linear-gradient(155deg, rgba(127, 29, 29, 0.35) 0%, #10182b 65%) !important; opacity: 0.92; }
    .combi-card-live { border: 2px solid #f59e0b !important; background: linear-gradient(155deg, rgba(120, 53, 15, 0.35) 0%, #10182b 65%) !important; }

    .combi-hdr { display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 0.5rem; margin-bottom: 0.55rem; padding-bottom: 0.45rem; border-bottom: 1px solid rgba(148, 163, 184, 0.15); }
    .combi-title { font-size: 0.98rem; font-weight: 900; color: #ffffff; }
    .combi-odds { font-size: 1.02rem; font-weight: 900; padding: 0.24rem 0.72rem; border-radius: 8px; }
    .safest-crown { display: inline-block; font-size: 0.74rem; font-weight: 900; padding: 0.20rem 0.62rem; border-radius: 7px; background: #10b981; color: #04130d; margin-left: 0.45rem; }
    .ev-crown { display: inline-block; font-size: 0.74rem; font-weight: 900; padding: 0.20rem 0.62rem; border-radius: 7px; background: #fbbf24; color: #050810; margin-left: 0.45rem; }
    .st-pill-gagnant { display: inline-block; font-size: 0.76rem; font-weight: 900; padding: 0.20rem 0.65rem; border-radius: 7px; background: #10b981; color: #04130d; margin-left: 0.45rem; }
    .st-pill-perdant { display: inline-block; font-size: 0.76rem; font-weight: 900; padding: 0.20rem 0.65rem; border-radius: 7px; background: #ef4444; color: #ffffff; margin-left: 0.45rem; }
    .st-pill-encours { display: inline-block; font-size: 0.76rem; font-weight: 900; padding: 0.20rem 0.65rem; border-radius: 7px; background: rgba(245, 158, 11, 0.24); border: 1px solid #fbbf24; color: #fde68a; margin-left: 0.45rem; }

    .ko-badge-av { display: inline-block; font-size: 0.74rem; font-weight: 900; padding: 0.20rem 0.62rem; border-radius: 7px; background: rgba(16, 185, 129, 0.18); border: 1px solid #34d399; color: #6ee7b7; margin-left: 0.45rem; }
    .ko-badge-live { display: inline-block; font-size: 0.74rem; font-weight: 900; padding: 0.20rem 0.62rem; border-radius: 7px; background: rgba(239, 68, 68, 0.22); border: 1px solid #f87171; color: #fca5a5; margin-left: 0.45rem; }

    .combi-leg { background: rgba(15, 23, 42, 0.85); border: 1px solid rgba(148, 163, 184, 0.15); border-radius: 10px; padding: 0.62rem 0.85rem; margin-bottom: 0.48rem; display: flex; justify-content: space-between; align-items: center; gap: 0.65rem; font-size: 0.86rem; }
    .combi-leg-won { background: rgba(6, 78, 59, 0.42) !important; border: 1.5px solid #10b981 !important; }
    .combi-leg-lost { background: rgba(127, 29, 29, 0.28) !important; border: 1px solid rgba(239, 68, 68, 0.45) !important; opacity: 0.78; }

    .mkt-pill-buteur { display: inline-block; font-size: 0.76rem; font-weight: 900; padding: 0.20rem 0.58rem; border-radius: 6px; background: rgba(244, 63, 94, 0.24); border: 1px solid #fb7185; color: #ffe4e6; margin-right: 0.45rem; }
    .mkt-pill-passeur { display: inline-block; font-size: 0.76rem; font-weight: 900; padding: 0.20rem 0.58rem; border-radius: 6px; background: rgba(14, 165, 233, 0.26); border: 1px solid #38bdf8; color: #e0f2fe; margin-right: 0.45rem; }
    .mkt-pill-decisif { display: inline-block; font-size: 0.76rem; font-weight: 900; padding: 0.20rem 0.58rem; border-radius: 6px; background: rgba(168, 85, 247, 0.26); border: 1px solid #c084fc; color: #f3e8ff; margin-right: 0.45rem; }
    .leg-hit-badge { display: inline-block; font-size: 0.76rem; font-weight: 900; padding: 0.20rem 0.62rem; border-radius: 6px; background: #10b981; color: #04130d; margin-left: 0.45rem; }
    .leg-miss-badge { display: inline-block; font-size: 0.74rem; font-weight: 900; padding: 0.18rem 0.55rem; border-radius: 6px; background: rgba(239, 68, 68, 0.25); border: 1px solid #f87171; color: #fca5a5; margin-left: 0.45rem; }
    .leg-live-badge { display: inline-block; font-size: 0.72rem; font-weight: 800; padding: 0.16rem 0.50rem; border-radius: 6px; background: rgba(245, 158, 11, 0.20); border: 1px solid #fbbf24; color: #fde68a; margin-left: 0.45rem; }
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
# 2. PERSISTANCE LOCALE & SYNCHRONISATION GITHUB (MISSION 2)
# =====================================================================
FICHIER_CONFIG = os.path.join(BASE_DIR, "config_buteur.json")
FICHIER_ANALYSES = os.path.join(BASE_DIR, "analyses_buteur.json")
FICHIER_LIVE = os.path.join(BASE_DIR, "live_buteur.json")
FICHIER_COTES_COMBIS = os.path.join(BASE_DIR, "cotes_combis_buteur.json")
FICHIER_JEUX_JOUES = os.path.join(BASE_DIR, "jeux_joues_buteur.json")
FICHIER_ALERTES_HISTO = os.path.join(BASE_DIR, "alertes_radar_histo.json")
FICHIER_BILAN_LIVES = os.path.join(BASE_DIR, "bilan_lives.json")


def _lire_secret_streamlit(nom: str, defaut: str = "") -> str:
    try:
        if nom in st.secrets:
            return str(st.secrets[nom]).strip()
    except Exception:
        pass
    return os.environ.get(nom, defaut)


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


def _sync_gh(local_path: str, repo_name: str, msg: str = ""):
    gh_tok = st.session_state.get("_gh_token", "")
    gh_rep = st.session_state.get("_gh_repo", "")
    if gh_tok and gh_rep:
        mb.sync_fichier_vers_github(local_path, repo_name, gh_tok, gh_rep, message_commit=msg)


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


def render_section(titre: str, sous_titre: str = "", dot_color: str = "#38bdf8"):
    st.markdown(
        f'<div class="sec-head">'
        f'<div class="sec-title"><span class="sec-dot" style="background:{dot_color};"></span>{_esc(titre)}</div>'
        f'<div class="sec-sub">{_esc(sous_titre)}</div>'
        f'</div>',
        unsafe_allow_html=True,
    )


# =====================================================================
# 3. MOTEUR IA (GEMINI 3.5 FLASH-LITE PAR DÉFAUT — MISSION 1)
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


# =====================================================================
# 4. PILOTE 100 % AUTOMATIQUE (MISSION 1, 2, 3, 4, 5, 6)
# =====================================================================
def executer_pilote_automatique_global(
    date_cible_str: str,
    ligues_choisies: list,
    api_key: str = "",
    modele_ia: str = "gemini-3.5-flash-lite",
    audit_auto_actif: bool = True,
    odds_api_key: str = "",
    max_audits_cycle: int = 1,
) -> tuple[bool, list]:
    cle_verrou = f"_pilote_lock_{date_cible_str}"
    maintenant_ts = time.time()
    dernier_run = float(st.session_state.get(cle_verrou, 0.0))
    cache_key_aff = f"aff_auto_{date_cible_str}_{'_'.join(sorted(ligues_choisies))}"
    if (maintenant_ts - dernier_run) < 20.0 and cache_key_aff in st.session_state:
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
        lv_ancien = tous_l_cur.get(k_a)
        ts_fin = float((lv_ancien or {}).get("ts_termine") or 0.0)
        en_verif_post = bool(lv_ancien and lv_ancien.get("termine") and ts_fin > 0 and (time.time() - ts_fin) < 900)
        if st_code in ("EN_COURS", "TERMINE") or k_a in tous_l_cur:
            if not (lv_ancien and lv_ancien.get("termine")) or en_verif_post:
                taches_live.append((k_a, v_a, lv_ancien))

    if taches_h60:
        def _job_h60(item):
            k_a, v_a = item
            comp_r = mb.recuperer_compos_espn_auto(
                v_a["match"], dt_cible, competition_hint=v_a.get("competition", "")
            )
            if comp_r and comp_r.get("compos_publiees"):
                return k_a, mb.appliquer_verdict_compos_sur_analyse(v_a, comp_r)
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
                    or lv_nouveau.get("termine") != lv_ancien.get("termine")
                ):
                    a_bouge = True
        if lot_live_sauvegarde:
            sauvegarder_live_lot(lot_live_sauvegarde)

    return a_bouge, affiches


# =====================================================================
# 5. MOTEUR TICKETS COMBINÉS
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
        cands = [c for c in src if c["cote_totale"] >= p["seuil"] and c["k"] <= p["max_k"] and c["sig"] not in pris and len({str(lg.get("equipe") or "").strip().lower() for lg in c.get("legs", []) if str(lg.get("equipe") or "").strip()}) == len([lg for lg in c.get("legs", []) if str(lg.get("equipe") or "").strip()])] or [c for c in combos_mixtes if c["cote_totale"] >= p["seuil"] and c["sig"] not in pris and len({str(lg.get("equipe") or "").strip().lower() for lg in c.get("legs", []) if str(lg.get("equipe") or "").strip()}) == len([lg for lg in c.get("legs", []) if str(lg.get("equipe") or "").strip()])]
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
# 6. INITIALISATION, PILOTE 25s & NAVIGATION MOBILE-FIRST
# =====================================================================
cfg = charger_config()
tous_a_init = charger_analyses()
today_str = date.today().strftime("%d/%m/%Y")
demain_str = (date.today() + timedelta(days=1)).strftime("%d/%m/%Y")

dates_disp = sorted(list({today_str, demain_str} | {v.get("date") for v in tous_a_init.values() if v.get("date")}), key=_cle_tri_date)
if st.session_state.get("date_buteur_ui") not in dates_disp:
    st.session_state["date_buteur_ui"] = today_str

if "ligues_choisies_ui" not in st.session_state:
    st.session_state["ligues_choisies_ui"] = list(cfg.get("ligues_choisies") or _ligues_par_defaut())

with st.sidebar:
    st.markdown(
        '<div class="sidebar-header-box">'
        '<div class="sidebar-header-title">⚙️ Réglages Rapides</div>'
        '<div class="sidebar-header-sub">Journée, championnats &amp; synchronisation</div>'
        '</div>',
        unsafe_allow_html=True,
    )

    date_active = st.selectbox("📅 Journée :", options=dates_disp, key="date_buteur_ui")

    st.markdown(f"**🏆 Championnats ({len(st.session_state['ligues_choisies_ui'])}/{len(TOUS_NOMS_LIGUES)})**")
    qb1, qb2, qb3 = st.columns(3)
    if qb1.button("✅ Tous", key="btn_lig_all", use_container_width=True):
        st.session_state["ligues_choisies_ui"] = list(TOUS_NOMS_LIGUES)
        st.rerun()
    if qb2.button("🇪🇺 Europe", key="btn_lig_uefa", use_container_width=True):
        uefa_l = [n for n in TOUS_NOMS_LIGUES if any(k in n.lower() for k in ("champion", "europa", "conference", "uefa"))]
        st.session_state["ligues_choisies_ui"] = uefa_l or list(TOUS_NOMS_LIGUES)
        st.rerun()
    if qb3.button("🏆 Top + C1", key="btn_lig_top", use_container_width=True):
        st.session_state["ligues_choisies_ui"] = _ligues_par_defaut()
        st.rerun()

    ligues_choisies = st.multiselect(
        "Compétitions actives :",
        options=TOUS_NOMS_LIGUES,
        key="ligues_choisies_ui",
        label_visibility="collapsed",
    )
    if not ligues_choisies:
        ligues_choisies = _ligues_par_defaut()

    pilote_auto_actif = st.toggle("🤖 Pilote Auto (Matchs + H-60 + Live 25s)", value=True, key="tgl_pilote_global")
    audit_auto_actif = st.toggle("⚡ Audit IA automatique", value=cfg.get("audit_auto_actif", True))

    with st.expander("🔐 Clés API, GitHub & Modèle IA", expanded=False):
        modeles_dispo = ["gemini-3.5-flash-lite", "gemini-2.5-pro"]
        idx_mod = modeles_dispo.index(cfg.get("modele_ia")) if cfg.get("modele_ia") in modeles_dispo else 0
        modele_ia = st.selectbox("Modèle IA :", modeles_dispo, index=idx_mod)
        api_key = st.text_input("Clé API Gemini", value=cfg.get("api_key", ""), type="password")
        odds_api_key = st.text_input("Clé The Odds API (FR)", value=cfg.get("odds_api_key", ""), type="password")
        ntfy_topic = st.text_input("Canal Push Android (ntfy)", value=cfg.get("ntfy_topic", ""), placeholder="ex: buteur_quant_9942")
        github_token = st.text_input("GitHub Token", value=cfg.get("github_token", ""), type="password")
        github_repo = st.text_input("Dépôt GitHub (pseudo/repo)", value=cfg.get("github_repo", ""), placeholder="ex: didiermusy/buteur-quant")

    if st.button("💾 Enregistrer ma config", type="primary", use_container_width=True):
        sauvegarder_config(api_key, odds_api_key, ntfy_topic, github_token, github_repo, ligues_choisies, audit_auto_actif, modele_ia)
        st.success("✅ Configuration enregistrée !")
        st.rerun()

st.session_state["_gh_token"] = github_token
st.session_state["_gh_repo"] = github_repo

est_cold_start = not st.session_state.get("_premier_rendu_ok", False)
if pilote_auto_actif:
    if est_cold_start:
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

# Synchronisation centralisée des radars vivants et du Bilan (Cold-Start silencieux au 1er rendu)
alertes_2_top, nb_new_notifs = mb.synchroniser_radars_et_bilan(
    tous_live=tous_l,
    date_str=date_active,
    histo_path=FICHIER_ALERTES_HISTO,
    bilan_path=FICHIER_BILAN_LIVES,
    ligues_choisies=ligues_choisies,
    ntfy_topic=ntfy_topic,
    cold_start_silencieux=est_cold_start,
)
if nb_new_notifs > 0:
    jouer_sonnerie_alerte_pc()
    _sync_gh(FICHIER_BILAN_LIVES, "bilan_lives.json", "nouvelle alerte live")

analyses_jour = {k: v for k, v in tous_a.items() if v.get("date") == date_active and v.get("competition") in filtre_ligues_set}
live_jour = {k: v for k, v in tous_l.items() if v.get("date") == date_active and v.get("competition") in filtre_ligues_set}
nb_compos_h60 = sum(1 for v in analyses_jour.values() if (v.get("resultat") or {}).get("mode_h60"))

nb_ppp_top = sum(1 for a in alertes_2_top if a.get("radar_tier") == "+++")
nb_pp_top = sum(1 for a in alertes_2_top if a.get("radar_tier") == "++")

bilan_all = charger_bilan_lives()
bilan_jour_list = [v for v in bilan_all.values() if v.get("date") == date_active]
nb_bilan_g = sum(1 for x in bilan_jour_list if x.get("statut") == "GAGNE")
nb_bilan_p = sum(1 for x in bilan_jour_list if x.get("statut") == "PERDU")

chip_pilote = '<span class="status-chip status-chip-ok">🤖 LIVE 25s</span>' if pilote_auto_actif else ""
chip_gh = '<span class="status-chip status-chip-ok">☁️ GITHUB SYNC</span>' if (github_token and github_repo) else ""
chip_ppp = f'<span class="status-chip status-chip-darkg">🌲 +++ {nb_ppp_top}</span>' if nb_ppp_top > 0 else ""
chip_pp = f'<span class="status-chip status-chip-lightg">🌿 ++ {nb_pp_top}</span>' if nb_pp_top > 0 else ""
chip_bilan = f'<span class="status-chip">📊 Bilan {nb_bilan_g}✅ / {nb_bilan_p}❌</span>'

st.markdown(
    f'<div class="top-bar"><div><div class="top-bar-title">⚽ BUTEUR_QUANT PRO</div>'
    f'<div class="top-bar-sub">{_esc(modele_ia)} • Scan Autonome • Anti-Rafale 4 Verrous • Bilan &amp; ROI Auto</div></div>'
    f'<div><span class="status-chip">📅 {_esc(date_active)}</span>{chip_pilote}{chip_gh}{chip_ppp}{chip_pp}{chip_bilan}</div></div>',
    unsafe_allow_html=True,
)

if st.session_state.get("onglet_actif") not in ("LIVE", "TICKETS", "PREMATCH", "BILAN", "AUDIT"):
    st.session_state["onglet_actif"] = "LIVE"
ong = st.session_state["onglet_actif"]

st.markdown('<div class="nav-marker"></div>', unsafe_allow_html=True)
n1, n2, n3, n4, n5 = st.columns(5)
if n1.button(f"①  DIRECT RADAR\n🌲+++ ({nb_ppp_top}) • 🌿++ ({nb_pp_top}) vivantes", key="nav_lv", type="primary" if ong == "LIVE" else "secondary", use_container_width=True):
    st.session_state["onglet_actif"] = "LIVE"; st.rerun()
if n2.button("②  TICKETS COMBINÉS\n🎟️ Paliers >5 • >10 • >20 • >50", key="nav_tk", type="primary" if ong == "TICKETS" else "secondary", use_container_width=True):
    st.session_state["onglet_actif"] = "TICKETS"; st.rerun()
if n3.button(f"③  PROGRAMME & AUDITS\n📋 {len(analyses_jour)}/{len(affiches_jour_auto)} • 🟢 {nb_compos_h60} H-60", key="nav_pm", type="primary" if ong == "PREMATCH" else "secondary", use_container_width=True):
    st.session_state["onglet_actif"] = "PREMATCH"; st.rerun()
if n4.button(f"④  BILAN & STATS LIVES\n🏆 {nb_bilan_g}✅ • ❌ {nb_bilan_p} ({len(bilan_jour_list)} total)", key="nav_bl", type="primary" if ong == "BILAN" else "secondary", use_container_width=True):
    st.session_state["onglet_actif"] = "BILAN"; st.rerun()
if n5.button("⑤ AUDIT COMPLET\n🔍 Moteur & 6 points", key="nav_au", type="primary" if ong == "AUDIT" else "secondary", use_container_width=True):
    st.session_state["onglet_actif"] = "AUDIT"; st.rerun()


# =====================================================================
# ONGLET 1 : DIRECT RADAR (ALERTES VIVANTES + RELAIS PAR ÉQUIPE)
# =====================================================================
if ong == "LIVE":
    st.markdown(
        '<div class="action-guide action-guide-ok"><span>👉 <strong>Direct Radar (Anti-Rafale 4 Verrous) :</strong> '
        '<strong>1 joueur actif max par équipe</strong> (relais automatique dès qu\'il marque ou sort remplacé). '
        'Chaque alerte reste affichée tant qu\'elle n\'a pas gagné ou jusqu\'à la fin du match.</span></div>',
        unsafe_allow_html=True,
    )

    c_l1, c_l2 = st.columns([1.6, 1.0])
    with c_l1:
        if st.button("🔄 Actualiser Direct & Bilan maintenant", type="primary", use_container_width=True):
            with st.spinner("Synchronisation ESPN & Bilan..."):
                executer_pilote_automatique_global(
                    date_active, ligues_choisies, api_key, modele_ia, audit_auto_actif, odds_api_key, max_audits_cycle=5
                )
            st.rerun()
    with c_l2:
        if st.button("🔔 Tester alarme + Push Android", use_container_width=True):
            jouer_sonnerie_alerte_pc()
            if ntfy_topic:
                mb.envoyer_notification_android_ntfy(ntfy_topic, "Test Buteur_Quant Pro", "Les notifications push Android fonctionnent parfaitement !")
                st.toast("Notification test envoyée sur ton Android !")

    live_act = {k: v for k, v in charger_live().items() if v.get("date") == date_active and v.get("competition") in filtre_ligues_set}
    alertes_all = alertes_2_top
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

    if not opps_filtrees:
        st.markdown(
            '<div class="live-radar-empty">'
            '<div style="font-size:1.08rem;font-weight:900;color:#ffffff;margin-bottom:0.30rem;">📡 Direct Radar en veille active</div>'
            '<div>Aucune opportunité en cours à cette seconde. Dès qu\'un signal se déclenche, il reste épinglé ici jusqu\'au but ou à la fin du match.</div>'
            '</div>',
            unsafe_allow_html=True,
        )
    else:
        render_section(
            f"Alertes Vivantes en Cours ({len(opps_filtrees)}) — Maintien jusqu\'au gain ou FT",
            "1 slot actif par équipe • Bascule automatique vers ④ BILAN & STATS LIVES à la résolution",
            "#10b981",
        )

        for cu in opps_filtrees:
            tier = cu.get("radar_tier", "++")
            sc_val = min(100.0, max(0.0, float(cu.get("Score Live", 90.0))))
            if tier == "+++":
                card_cls = "live-alert-ppp"
                tier_badge = '<span class="badge-tier-ppp">🌲 +++ SIÈGE &amp; BOMBARDEMENT</span>'
                mkt_cls = "live-market-ppp"
                gauge_cls = "score-gauge-fill-ppp"
            else:
                card_cls = "live-alert-pp"
                tier_badge = '<span class="badge-tier-pp">🌿 ++ CONTRE-PIED / FAVORI MENÉ</span>'
                mkt_cls = "live-market-pp"
                gauge_cls = "score-gauge-fill-pp"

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
                f'<span class="{mkt_cls}">{_esc(cu["marche_conseille"])} • Score {sc_val:.1f}/100 • Cote ~{cu["Cote Buteur Live"]:.2f}</span>'
                f'</div>'
                f'<div class="score-gauge-wrap"><div class="{gauge_cls}" style="width:{sc_val:.0f}%;"></div></div>'
                f'<div class="live-proofs-box">'
                f'<strong>Preuves terrain vérifiées ({len(cu["preuves_ultra"])}) :</strong> {_esc("  •  ".join(cu["preuves_ultra"]))}'
                f'</div></div>',
                unsafe_allow_html=True,
            )

    matchs_en_cours = []
    for _, lv in live_act.items():
        st_c, _ = determiner_statut_match_auto(lv.get("date", date_active), lv.get("heure", ""), lv)
        if st_c == "EN_COURS" and not lv.get("termine"):
            matchs_en_cours.append(lv)
    matchs_en_cours.sort(key=lambda x: (str(x.get("heure") or "99:99"), str(x.get("match") or "")))

    render_section(
        f"🔴 Matchs en Direct ({len(matchs_en_cours)} en cours)",
        "Score, minute & cibles live sur tes championnats sélectionnés",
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

                scorers_html = f'<div class="ongoing-scorers-bar">Buteurs &amp; Passeurs : {_esc("  •  ".join(buteurs_list))}</div>' if buteurs_list else ""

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
                    if jl.get("Remplacé"):
                        badges_j += ' <span class="leg-miss-badge">🔄 Sorti</span>'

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
        '<div class="action-guide action-guide-gold"><span>👉 <strong>Tickets Combinés Automatisés :</strong> Générés automatiquement à partir de tes championnats sélectionnés.</span></div>',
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
                f"⏳ **En attente des compositions officielles H-60** pour **{vague_sel}** ({nb_compos_h60}/{len(analyses_jour)} match(s) H-60 verrouillé(s)). "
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

        render_section("Les 4 Paliers de Tickets Combinés", "Sélection multi-matchs calibrée selon l'Expected Value", "#38bdf8")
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
                suivi_tk_badge = f'<span class="leg-hit-badge">🏆 {nb_gagnes_tk}/{len(tk["legs"])} VALIDÉ(S)</span>' if (nb_gagnes_tk > 0 and not a_un_perdu_tk) else ""

                st.markdown(
                    f'<div class="{card_tk_cls}"><div class="combi-hdr"><div class="combi-title">{_esc(pal["titre"])}{couronne_html}{badge_ko}{suivi_tk_badge}</div>'
                    f'<div class="combi-odds" style="background:{pal["badge_bg"]};color:#050810;">Cote {tk["cote_totale"]:.2f}</div></div>'
                    f'{legs_html}</div>',
                    unsafe_allow_html=True,
                )


# =====================================================================
# ONGLET 3 : PROGRAMME & AUDITS PRÉ-MATCH (GEMINI 3.5 FLASH-LITE)
# =====================================================================
elif ong == "PREMATCH":
    affiches_dispo = affiches_jour_auto or []
    a_auditer = [a for a in affiches_dispo if f"{date_active}|{a['match']}" not in analyses_jour]

    st.markdown(
        f'<div class="action-guide action-guide-ok"><span>🤖 <strong>Chargement &amp; Audit Automatisés ({_esc(modele_ia)}) :</strong> '
        f'Les matchs ouverts de tes <strong>{len(ligues_choisies)} championnat(s) sélectionné(s)</strong> se chargent, s\'auditent et se sauvegardent sur GitHub automatiquement. '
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
            with st.spinner("Chargement des matchs ouverts..."):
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
                    txt_aud.info(f"Audit IA ({modele_ia}) en cours ({idx}/{len(lot)}) : **{af['match']}**...")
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
        render_section(f"Matchs ouverts du {date_active} — Championnats choisis", f"{len(a_auditer)} en attente • {len(affiches_dispo) - len(a_auditer)} audité(s)", "#34d399")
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
            format_func=lambda k: f"{analyses_jour[k].get('heure', '')} • {analyses_jour[k]['match']} ({'🟢 Compo H-60 OK' if (analyses_jour[k].get('resultat') or {}).get('mode_h60') else '⏳ Attente H-60 auto'})",
        )
        v_cur = analyses_jour[cle_sel]
        res_cur = v_cur.get("resultat") or {}
        ctx_cur = v_cur.get("contexte_match") or {}
        _, st_m_lbl = determiner_statut_match_auto(v_cur["date"], v_cur.get("heure", ""), live_jour.get(cle_sel))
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
            if st.button("🔄 Actualiser la compo officielle H-60 (ESPN)", key="btn_h60_one", use_container_width=True):
                with st.spinner("Vérification compo officielle ESPN..."):
                    d_str = str(v_cur.get("date", "")).strip()
                    fmt = "%d/%m/%Y" if "/" in d_str else "%Y-%m-%d"
                    dt_m = datetime.strptime(d_str, fmt).date()
                    verd = mb.recuperer_compos_espn_auto(v_cur["match"], dt_m, v_cur.get("competition", ""))
                    if verd and verd.get("compos_publiees"):
                        v_maj = mb.appliquer_verdict_compos_sur_analyse(v_cur, verd)
                        sauvegarder_analyse(cle_sel, v_maj)
                        st.success("Compo officielle ESPN appliquée !")
                        st.rerun()
                    else:
                        st.info("Compo officielle ESPN pas encore publiée.")
        with cb2:
            if st.button("📡 Envoyer ce match vers le Direct Live", key="btn_send_live", type="primary", use_container_width=True):
                lv_new = recalculer_live_complet(v_cur, live_jour.get(cle_sel), odds_api_key=odds_api_key)
                sauvegarder_live(cle_sel, lv_new)
                st.session_state["onglet_actif"] = "LIVE"
                st.rerun()


# =====================================================================
# ONGLET 4 : BILAN & STATS LIVES 100 % AUTOMATIQUE (MISSION 6)
# =====================================================================
elif ong == "BILAN":
    st.markdown(
        '<div class="action-guide action-guide-ok"><span>📊 <strong>Bilan &amp; Stats Lives Automatique :</strong> '
        '100 % des alertes déclenchées (gagnantes comme perdantes) sont enregistrées automatiquement ici et résolues via ESPN (avec double contrôle +10 min pour les passes décisives).</span></div>',
        unsafe_allow_html=True,
    )

    vue_bilan = st.radio(
        "Périmètre d'analyse :",
        options=[f"Journée du {date_active}", "Historique complet (30 derniers jours)"],
        horizontal=True,
    )

    bilan_data = charger_bilan_lives()
    if vue_bilan.startswith("Journée"):
        items_bilan = [v for v in bilan_data.values() if v.get("date") == date_active]
    else:
        items_bilan = list(bilan_data.values())

    items_bilan.sort(key=lambda x: float(x.get("ts_debut", 0.0)), reverse=True)

    gagnes = [x for x in items_bilan if x.get("statut") == "GAGNE"]
    perdus = [x for x in items_bilan if x.get("statut") == "PERDU"]
    en_cours = [x for x in items_bilan if x.get("statut") not in ("GAGNE", "PERDU")]
    termines = gagnes + perdus

    taux_reussite = round((len(gagnes) / len(termines)) * 100.0, 1) if termines else 0.0
    profit_unites = round(sum(float(x.get("cote_alerte", 2.0)) - 1.0 for x in gagnes) - float(len(perdus)), 2)
    roi_pct = round((profit_unites / len(termines)) * 100.0, 1) if termines else 0.0

    k1, k2, k3, k4 = st.columns(4)
    k1.markdown(f'<div class="kpi-mini"><div class="kpi-mini-lbl">Alertes Émises</div><div class="kpi-mini-val">{len(items_bilan)} <span style="font-size:0.85rem;color:#94a3b8;">({len(en_cours)} en cours)</span></div></div>', unsafe_allow_html=True)
    k2.markdown(f'<div class="kpi-mini"><div class="kpi-mini-lbl">✅ Gagnées / ❌ Perdues</div><div class="kpi-mini-val"><span style="color:#34d399;">{len(gagnes)}</span> / <span style="color:#f87171;">{len(perdus)}</span></div></div>', unsafe_allow_html=True)
    k3.markdown(f'<div class="kpi-mini"><div class="kpi-mini-lbl">Taux de Réussite</div><div class="kpi-mini-val" style="color:#38bdf8;">{taux_reussite:.1f}%</div></div>', unsafe_allow_html=True)
    couleur_roi = "#34d399" if profit_unites >= 0 else "#f87171"
    k4.markdown(f'<div class="kpi-mini"><div class="kpi-mini-lbl">Bilan Net (1u / alerte)</div><div class="kpi-mini-val" style="color:{couleur_roi};">{profit_unites:+.2f}u ({roi_pct:+.1f}%)</div></div>', unsafe_allow_html=True)

    # Ventilation comparative +++ Siège vs ++ Contre-Pied
    c_v1, c_v2 = st.columns(2)
    for col_v, tier_code, titre_t in [(c_v1, "+++", "🌲 Radar +++ (Siège & Bombardement)"), (c_v2, "++", "🌿 Radar ++ (Favori Mené / Contre-Pied)")]:
        sub_t = [x for x in termines if x.get("radar_tier") == tier_code]
        g_t = [x for x in sub_t if x.get("statut") == "GAGNE"]
        p_t = [x for x in sub_t if x.get("statut") == "PERDU"]
        tr_t = round((len(g_t) / len(sub_t)) * 100.0, 1) if sub_t else 0.0
        prof_t = round(sum(float(x.get("cote_alerte", 2.0)) - 1.0 for x in g_t) - float(len(p_t)), 2)
        with col_v:
            st.markdown(
                f'<div class="combi-card"><div class="combi-title">{titre_t}</div>'
                f'<div style="color:#cbd5e1;font-size:0.88rem;margin-top:0.35rem;">'
                f'Résolus : <strong>{len(sub_t)}</strong> ({len(g_t)}✅ / {len(p_t)}❌) • '
                f'Réussite : <strong>{tr_t:.1f}%</strong> • Net : <strong style="color:{"#34d399" if prof_t >= 0 else "#f87171"};">{prof_t:+.2f}u</strong>'
                f'</div></div>',
                unsafe_allow_html=True,
            )

    if not items_bilan:
        st.info("Aucune alerte enregistrée sur cette période. Dès qu'une alerte sonne, elle apparaît automatiquement ici.")
    else:
        render_section("Journal Complet des Alertes (100 % des signaux)", "Copie ou exporte ce tableau le soir pour calibrer les seuils", "#38bdf8")
        lignes_df = []
        for x in items_bilan:
            st_raw = x.get("statut", "EN_COURS")
            st_lbl = "✅ GAGNÉ" if st_raw == "GAGNE" else ("❌ PERDU" if st_raw == "PERDU" else "⏳ EN COURS")
            lignes_df.append({
                "Date": x.get("date", ""),
                "Heure": x.get("heure_debut", ""),
                "Radar": x.get("radar_tier", ""),
                "Match": x.get("match", ""),
                "Joueur": x.get("joueur", ""),
                "Marché": x.get("marche_initial", ""),
                "Min": f"{x.get('minute_alerte', 0)}'",
                "Score Live": x.get("score_live_initial", 0.0),
                "Cote": float(x.get("cote_alerte", 0.0)),
                "Stats Finales": f"{x.get('buts_finaux', 0)}⚽ / {x.get('passes_finales', 0)}🅰️",
                "Statut": st_lbl,
            })
        st.dataframe(pd.DataFrame(lignes_df), use_container_width=True, hide_index=True)

        with st.expander("📋 Export texte rapide pour analyse algorithmique du soir"):
            resume_lignes = [
                f"BILAN {vue_bilan.upper()} | Total: {len(items_bilan)} | Gagnés: {len(gagnes)} | Perdus: {len(perdus)} | Taux: {taux_reussite}% | Net: {profit_unites:+.2f}u (ROI {roi_pct:+.1f}%)"
            ]
            for r in lignes_df:
                resume_lignes.append(
                    f"- [{r['Radar']}] {r['Date']} {r['Heure']} ({r['Min']}) | {r['Match']} | {r['Joueur']} | {r['Marché']} @{r['Cote']:.2f} | Score {r['Score Live']} -> {r['Statut']} ({r['Stats Finales']})"
                )
            st.text_area("Copie ce bloc et colle-le dans notre conversation le soir :", value="\n".join(resume_lignes), height=220)

        # --- ANALYSE DU POURQUOI & OPTIMISATION ---
        with st.expander("🔍 Analyse du pourquoi & Pistes d'optimisation", expanded=True):
            if not termines:
                st.info("Pas encore d'alertes terminées (GAGNÉ/PERDU) sur cette période pour dégager des tendances fiables.")
            else:
                def _stats_groupe(items_g):
                    nb = len(items_g)
                    g = sum(1 for x in items_g if x.get('statut') == 'GAGNE')
                    p = sum(1 for x in items_g if x.get('statut') == 'PERDU')
                    taux = round((g / nb) * 100.0, 1) if nb else 0.0
                    net = round(sum(float(x.get('cote_alerte', 2.0)) - 1.0 for x in items_g if x.get('statut') == 'GAGNE') - float(p), 2)
                    roi = round((net / nb) * 100.0, 1) if nb else 0.0
                    return nb, g, p, taux, net, roi

                # 1. Par tranche de cotes (incluant < 2.00)
                st.markdown("**1. Performance par tranche de cotes**")
                tranches_cotes = [
                    ("< 1.80", lambda c: c < 1.80),
                    ("1.80 – 2.00", lambda c: 1.80 <= c < 2.00),
                    ("2.00 – 3.00", lambda c: 2.00 <= c < 3.00),
                    ("> 3.00", lambda c: c >= 3.00),
                ]
                lignes_cotes = []
                for lbl, fn in tranches_cotes:
                    sub = [x for x in termines if fn(float(x.get('cote_alerte', 0.0) or 0.0))]
                    if sub:
                        nb, g, p, taux, net, roi = _stats_groupe(sub)
                        lignes_cotes.append({"Tranche": lbl, "Nb": nb, "G/P": f"{g}/{p}", "Réussite": f"{taux:.1f}%", "Net": f"{net:+.2f}u", "ROI": f"{roi:+.1f}%"})
                if lignes_cotes:
                    st.dataframe(pd.DataFrame(lignes_cotes), use_container_width=True, hide_index=True)

                # 2. Par créneau minute d'alerte
                st.markdown("**2. Performance par créneau minute d'alerte**")
                creneaux_min = [
                    ("0' – 25' (Précoce)", lambda m: m < 25),
                    ("25' – 45' (1re MT)", lambda m: 25 <= m < 45),
                    ("45' – 65' (Début 2e MT)", lambda m: 45 <= m < 65),
                    ("65'+ (Fin de match)", lambda m: m >= 65),
                ]
                lignes_min = []
                for lbl, fn in creneaux_min:
                    sub = [x for x in termines if fn(int(x.get('minute_alerte', 0) or 0))]
                    if sub:
                        nb, g, p, taux, net, roi = _stats_groupe(sub)
                        lignes_min.append({"Créneau": lbl, "Nb": nb, "G/P": f"{g}/{p}", "Réussite": f"{taux:.1f}%", "Net": f"{net:+.2f}u", "ROI": f"{roi:+.1f}%"})
                if lignes_min:
                    st.dataframe(pd.DataFrame(lignes_min), use_container_width=True, hide_index=True)

                # 3. Par compétition
                st.markdown("**3. Performance par compétition**")
                comps = sorted(set(x.get('competition', 'Inconnue') for x in termines))
                lignes_comp = []
                for comp in comps:
                    sub = [x for x in termines if x.get('competition', 'Inconnue') == comp]
                    nb, g, p, taux, net, roi = _stats_groupe(sub)
                    lignes_comp.append({"Ligue": comp, "Nb": nb, "G/P": f"{g}/{p}", "Réussite": f"{taux:.1f}%", "Net": f"{net:+.2f}u", "ROI": f"{roi:+.1f}%"})
                if lignes_comp:
                    st.dataframe(pd.DataFrame(lignes_comp), use_container_width=True, hide_index=True)

                # 4. Pistes d'ajustement automatiques
                pistes = []
                for row in lignes_cotes:
                    if row["Nb"] >= 3:
                        roi_val = float(row["ROI"].replace("%", ""))
                        if roi_val > 5:
                            pistes.append(f"✅ La tranche de cotes **{row['Tranche']}** performe bien ({row['ROI']} de ROI sur {row['Nb']} alertes).")
                        elif roi_val < -10:
                            pistes.append(f"⚠️ La tranche de cotes **{row['Tranche']}** est déficitaire ({row['ROI']} sur {row['Nb']} alertes) — vérifier les filtres sur ce profil.")
                for row in lignes_min:
                    if row["Nb"] >= 3:
                        roi_val = float(row["ROI"].replace("%", ""))
                        if roi_val < -10:
                            pistes.append(f"⏱️ Le créneau **{row['Créneau']}** sous-performe ({row['ROI']} sur {row['Nb']} alertes) — à resserrer.")
                        elif roi_val > 5:
                            pistes.append(f"🔥 Le créneau **{row['Créneau']}** est rentable ({row['ROI']} sur {row['Nb']} alertes).")
                if pistes:
                    st.markdown("**4. Leçons & pistes concrètes**")
                    for p in pistes:
                        st.markdown(f"- {p}")
                else:
                    st.caption("Encore un peu de volume (≥ 3 alertes par tranche/créneau) avant de tirer des conclusions fiables sur les filtres.")



# =====================================================================
# 7. PILOTE AUTOMATIQUE 25s (MISSION 3 — SANS DOUBLE APPEL)
# =====================================================================
if pilote_auto_actif and hasattr(st, "fragment"):
    @st.fragment(run_every="25s")
    def _frag_pilote_auto_global():
        bouge, _ = executer_pilote_automatique_global(
            date_active, ligues_choisies, api_key, modele_ia, audit_auto_actif, odds_api_key, max_audits_cycle=2
        )
        _, nb_new = mb.synchroniser_radars_et_bilan(
            tous_live=charger_live(),
            date_str=date_active,
            histo_path=FICHIER_ALERTES_HISTO,
            bilan_path=FICHIER_BILAN_LIVES,
            ligues_choisies=ligues_choisies,
            ntfy_topic=ntfy_topic,
            cold_start_silencieux=False,
        )
        if nb_new > 0:
            jouer_sonnerie_alerte_pc()
            _sync_gh(FICHIER_BILAN_LIVES, "bilan_lives.json", "nouvelle alerte live")
        if bouge or nb_new > 0:
            st.rerun()
    _frag_pilote_auto_global()

# =============================================
# ONGLET 5 : AUDIT COMPLET DU MOTEUR PRÉDICTIF
# =============================================
if ong == "AUDIT":
    try:
        from audit_moteur import afficher_audit_moteur_predictif
        afficher_audit_moteur_predictif()
    except Exception as _e_audit:
        st.warning(f"Audit moteur indisponible : {_e_audit}")

# --- Bloc lecture seule : Stats Live API-Football (pont) ---
import json as _json
from pathlib import Path as _Path
import pandas as _pd
import streamlit as _st

_BASE_PONT = _Path("/home/ubuntu/radar")
_MATCHS_PONT = _BASE_PONT / "matchs_live_du_jour.json"
_FIXTURES_DIR = _BASE_PONT / "stats_live_fixtures"

with _st.expander("⚽ Stats Live API-Football (pont 2 min)", expanded=False):
    if _MATCHS_PONT.exists() and _FIXTURES_DIR.exists():
        try:
            _matchs = _json.loads(_MATCHS_PONT.read_text(encoding="utf-8"))
        except Exception:
            _matchs = []
        _dispos = [
            m for m in _matchs
            if (_FIXTURES_DIR / f"{m.get('fixture_id')}.json").exists()
        ]
        if not _dispos:
            _st.info("Aucun match en 1H/2H avec stats joueurs disponibles pour l'instant.")
        else:
            _labels = {
                f"{m.get('match')} ({m.get('status')}) [{m.get('fixture_id')}]": str(m.get("fixture_id"))
                for m in _dispos
            }
            _choix = _st.selectbox("Match en cours", list(_labels.keys()), key="pont_live_select")
            _fid = _labels[_choix]
            _data = _json.loads((_FIXTURES_DIR / f"{_fid}.json").read_text(encoding="utf-8"))
            _st.caption(f"Dernière MAJ : {_data.get('maj_iso', 'n/a')} | {len(_data.get('joueurs', {}))} joueurs")
            _rows = []
            for _nom, _stats in _data.get("joueurs", {}).items():
                _rows.append({"Joueur": _nom, **_stats})
            if _rows:
                _df = _pd.DataFrame(_rows).sort_values(
                    by=["buts", "tirs_cadres", "tirs_totaux", "xG"],
                    ascending=False,
                )
                _st.dataframe(_df, use_container_width=True, hide_index=True)
    else:
        _st.info("Fichiers du pont API-Football non trouvés.")
