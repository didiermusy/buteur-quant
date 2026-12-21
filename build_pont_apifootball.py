import json, os, sys, time, urllib.request
from datetime import datetime, timezone

ENV_PATH = "/home/ubuntu/radar/.env"
OUT_PATH = "/home/ubuntu/radar/stats_joueurs_live_pont.json"

def load_env(path):
    if not os.path.exists(path):
        return
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip("'\""))

def get_json(url, key):
    req = urllib.request.Request(url, headers={"x-apisports-key": key})
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.loads(r.read().decode("utf-8"))

def atomic_write_json(path, payload):
    tmp_path = f"{path}.tmp.{os.getpid()}"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp_path, path)

def to_int(val, default=0):
    try:
        return int(val) if val is not None else default
    except (TypeError, ValueError):
        return default

def main():
    load_env(ENV_PATH)
    key = (os.environ.get("APIFOOTBALL_KEY") or "").strip()
    if not key:
        print("APIFOOTBALL_KEY manquante", file=sys.stderr)
        sys.exit(1)

    fixture_id = sys.argv[1] if len(sys.argv) > 1 else "1557521"
    pl = get_json(f"https://v3.football.api-sports.io/fixtures/players?fixture={fixture_id}", key)
    if pl.get("errors"):
        print("API errors:", pl["errors"], file=sys.stderr)
        sys.exit(2)

    joueurs = {}
    for team in (pl.get("response") or []):
        team_name = (team.get("team") or {}).get("name") or ""
        for entry in (team.get("players") or []):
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
    print(f"OK: {len(joueurs)} joueurs ecrits dans {OUT_PATH}")

if __name__ == "__main__":
    main()
