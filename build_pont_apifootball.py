import json
import os
import sys
import time
import urllib.request
from datetime import datetime, timezone

ENV_PATH = "/home/ubuntu/radar/.env"
OUT_PATH = "/home/ubuntu/radar/stats_joueurs_live_pont.json"
QUOTA_PATH = "/home/ubuntu/radar/.apifootball_quota.json"

DEFAULT_DAILY_LIMIT = 7500
MIN_REMAINING_GUARD = 20
ACTIVE_STATUSES = {"1H", "2H"}


def load_env(path):
    if not os.path.exists(path):
        return
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def to_int(val, default=0):
    try:
        return int(val) if val is not None else default
    except (TypeError, ValueError):
        return default


def atomic_write_json(path, payload):
    tmp_path = f"{path}.tmp.{os.getpid()}"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp_path, path)


def load_quota_state(path):
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    default_state = {
        "date_utc": today,
        "requests_used": 0,
        "api_remaining": None,
        "daily_limit": to_int(os.environ.get("APIFOOTBALL_DAILY_LIMIT"), DEFAULT_DAILY_LIMIT),
        "last_updated_utc": None,
    }
    if not os.path.exists(path):
        return default_state
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if data.get("date_utc") != today:
            return default_state
        data["requests_used"] = to_int(data.get("requests_used"), 0)
        data["daily_limit"] = to_int(os.environ.get("APIFOOTBALL_DAILY_LIMIT"), to_int(data.get("daily_limit"), DEFAULT_DAILY_LIMIT))
        return data
    except Exception:
        return default_state


def check_quota_guard(state, force=False):
    if force:
        return True, "force"
    remaining_local = state["daily_limit"] - state["requests_used"]
    if remaining_local <= MIN_REMAINING_GUARD:
        return False, f"quota local bas ({remaining_local} restantes <= {MIN_REMAINING_GUARD})"
    api_rem = state.get("api_remaining")
    if api_rem is not None and to_int(api_rem, 999999) <= MIN_REMAINING_GUARD:
        return False, f"quota API bas ({api_rem} restantes <= {MIN_REMAINING_GUARD})"
    return True, "ok"


def record_quota_usage(path, state, headers):
    state["date_utc"] = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    state["requests_used"] = to_int(state.get("requests_used"), 0) + 1
    rem_hdr = headers.get("x-ratelimit-requests-remaining") or headers.get("X-RateLimit-Remaining")
    if rem_hdr is not None and str(rem_hdr).strip().isdigit():
        state["api_remaining"] = int(str(rem_hdr).strip())
    state["last_updated_utc"] = datetime.now(timezone.utc).isoformat()
    atomic_write_json(path, state)


def get_json_with_quota(url, key, quota_state):
    req = urllib.request.Request(url, headers={"x-apisports-key": key})
    with urllib.request.urlopen(req, timeout=15) as r:
        body = r.read().decode("utf-8")
        record_quota_usage(QUOTA_PATH, quota_state, r.headers)
        return json.loads(body)


def parse_args(argv):
    force = "--force" in argv
    positional = [a for a in argv[1:] if not a.startswith("--")]
    fixture_id = positional[0] if len(positional) >= 1 else "1557521"
    status = positional[1].strip().upper() if len(positional) >= 2 else None
    return fixture_id, status, force


def main():
    load_env(ENV_PATH)
    key = (os.environ.get("APIFOOTBALL_KEY") or "").strip()
    if not key:
        print("APIFOOTBALL_KEY manquante", file=sys.stderr)
        sys.exit(1)

    fixture_id, status, force = parse_args(sys.argv)

    if status is not None and status not in ACTIVE_STATUSES and not force:
        print(f"SKIP: statut {status} hors fenetre 1H/2H (fixture {fixture_id})")
        sys.exit(0)

    quota_state = load_quota_state(QUOTA_PATH)
    allowed, reason = check_quota_guard(quota_state, force=force)
    if not allowed:
        print(f"STOP GARDE-FOU: {reason}", file=sys.stderr)
        sys.exit(4)

    pl = get_json_with_quota(
        f"https://v3.football.api-sports.io/fixtures/players?fixture={fixture_id}",
        key,
        quota_state,
    )
    if pl.get("errors"):
        print("API errors:", pl["errors"], file=sys.stderr)
        sys.exit(2)

    joueurs = {}
    for team in pl.get("response") or []:
        team_name = (team.get("team") or {}).get("name") or ""
        for entry in team.get("players") or []:
            p_info = entry.get("player") or {}
            name = (p_info.get("name") or "").strip()
            if not name:
                continue
            stats = (entry.get("statistics") or [{}])[0] or {}
            shots = stats.get("shots") or {}
            goals = stats.get("goals") or {}
            cards = stats.get("cards") or {}
            games = stats.get("games") or {}
            joueurs[name] = {
                "equipe": team_name,
                "tirs_cadres": to_int(shots.get("on")),
                "tirs_totaux": to_int(shots.get("total")),
                "passes_d": to_int(goals.get("assists")),
                "buts": to_int(goals.get("total")),
                "cartons_jaunes": to_int(cards.get("yellow")),
                "remplace": bool(games.get("substitute", False)),
                "xG": round(float(stats.get("xg") or stats.get("expected_goals") or goals.get("xg") or 0.0), 2),
            }

    if not joueurs:
        print("Payload vide: aucun joueur extrait, ecriture annulee", file=sys.stderr)
        sys.exit(3)

    payload = {
        "source": "api-football",
        "fixture_id": int(fixture_id),
        "maj_ts": int(time.time()),
        "maj_iso": datetime.now(timezone.utc).isoformat(),
        "joueurs": joueurs,
    }
    atomic_write_json(OUT_PATH, payload)
    print(
        f"OK: {len(joueurs)} joueurs ecrits dans {OUT_PATH} "
        f"(quota_local={quota_state['requests_used']}/{quota_state['daily_limit']}, "
        f"api_rem={quota_state.get('api_remaining')})"
    )


if __name__ == "__main__":
    main()
