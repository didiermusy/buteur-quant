import os
import re
import unicodedata
from datetime import datetime
from zoneinfo import ZoneInfo
import build_pont_apifootball as bp

API_BASE = "https://v3.football.api-sports.io"
SEUIL_OVER25 = 1.85   # <= 1.85 = ouvert (<= 1.65 = tres ouvert)
SEUIL_BTTS = 1.75     # <= 1.75 = les deux equipes marquent probable

def _norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode("ascii").lower()
    return re.sub(r"[^a-z0-9 ]+", " ", s).strip()

def _get_api_key() -> str:
    k = os.environ.get("APIFOOTBALL_KEY") or os.environ.get("API_FOOTBALL_KEY") or ""
    if not k and os.path.exists("/home/ubuntu/radar/.env"):
        with open("/home/ubuntu/radar/.env", "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line.startswith(("APIFOOTBALL_KEY=", "API_FOOTBALL_KEY=")):
                    k = line.split("=", 1)[1].strip().strip('"').strip("'")
                    break
    return k

def charger_fixtures_jour(dt_cible=None):
    key = _get_api_key()
    if not key:
        return [], None, {}
    if dt_cible is None:
        dt_cible = datetime.now(ZoneInfo("Europe/Paris")).date()
    quota = bp.load_quota_state(bp.QUOTA_PATH) if hasattr(bp, "load_quota_state") else {}
    url = f"{API_BASE}/fixtures?date={dt_cible.strftime('%Y-%m-%d')}"
    data = bp.get_json_with_quota(url, key, quota)
    return data.get("response") or [], key, quota

def trouver_fixture_id(nom_match: str, fixtures: list):
    parts = re.split(r"\s+vs\.?\s+|\s+-\s+|\s+–\s+", nom_match, flags=re.I)
    if len(parts) < 2:
        return None
    h_q, a_q = _norm(parts[0]), _norm(parts[1])
    h_toks = [t for t in h_q.split() if len(t) >= 3]
    a_toks = [t for t in a_q.split() if len(t) >= 3]
    for fx in fixtures:
        teams = fx.get("teams") or {}
        hn = _norm((teams.get("home") or {}).get("name", ""))
        an = _norm((teams.get("away") or {}).get("name", ""))
        if any(t in hn for t in h_toks) and any(t in an for t in a_toks):
            return (fx.get("fixture") or {}).get("id")
    return None

def est_match_ouvert_api(nom_match: str, fixtures: list, key: str, quota: dict) -> tuple[bool, str]:
    fid = trouver_fixture_id(nom_match, fixtures)
    if not fid:
        return False, "introuvable API-Football"
    try:
        # Bet 5 = Goals Over/Under
        d_ou = bp.get_json_with_quota(f"{API_BASE}/odds?fixture={fid}&bet=5", key, quota)
        over25 = None
        for item in d_ou.get("response") or []:
            for bk in item.get("bookmakers") or []:
                for bet in bk.get("bets") or []:
                    for val in bet.get("values") or []:
                        if str(val.get("value", "")).strip().lower() == "over 2.5":
                            over25 = float(val.get("odd"))
                            break
                    if over25:
                        break
                if over25:
                    break
            if over25:
                break

        if over25 is not None and over25 <= SEUIL_OVER25:
            tag = "TRES OUVERT" if over25 <= 1.65 else "OUVERT"
            return True, f"{tag} (Over 2.5 @ {over25})"

        # Bet 8 = Both Teams Score
        d_btts = bp.get_json_with_quota(f"{API_BASE}/odds?fixture={fid}&bet=8", key, quota)
        btts_yes = None
        for item in d_btts.get("response") or []:
            for bk in item.get("bookmakers") or []:
                for bet in bk.get("bets") or []:
                    for val in bet.get("values") or []:
                        if str(val.get("value", "")).strip().lower() == "yes":
                            btts_yes = float(val.get("odd"))
                            break
                    if btts_yes:
                        break
                if btts_yes:
                    break
            if btts_yes:
                break

        if btts_yes is not None and btts_yes <= SEUIL_BTTS:
            return True, f"OUVERT (BTTS Oui @ {btts_yes})"

        return False, f"ferme (Over 2.5={over25}, BTTS={btts_yes})"
    except Exception as e:
        return False, f"erreur odds: {e}"
