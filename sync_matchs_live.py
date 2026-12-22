import json
import os
import urllib.request
from pathlib import Path

BASE = Path("/home/ubuntu/radar")
ENV_PATH = BASE / ".env"
OUT_PATH = BASE / "matchs_live_du_jour.json"
TMP_PATH = BASE / "matchs_live_du_jour.json.tmp"
ACTIVE_STATUSES = {"1H", "2H"}


def load_api_key():
    if not ENV_PATH.exists():
        raise SystemExit("Fichier .env introuvable")
    for line in ENV_PATH.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line.startswith("APIFOOTBALL_KEY="):
            return line.split("=", 1)[1].strip().strip('"').strip("'")
    raise SystemExit("APIFOOTBALL_KEY introuvable dans .env")


def main():
    key = load_api_key()
    req = urllib.request.Request(
        "https://v3.football.api-sports.io/fixtures?live=all",
        headers={"x-apisports-key": key},
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        data = json.loads(resp.read().decode("utf-8"))

    out = []
    for item in data.get("response", []):
        fix = item.get("fixture", {})
        status = str(fix.get("status", {}).get("short") or "").strip().upper()
        fid = fix.get("id")
        if fid and status in ACTIVE_STATUSES:
            teams = item.get("teams", {})
            home = teams.get("home", {}).get("name", "")
            away = teams.get("away", {}).get("name", "")
            out.append({
                "fixture_id": str(fid),
                "status": status,
                "match": f"{home} - {away}",
            })

    TMP_PATH.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(TMP_PATH, OUT_PATH)
    print(f"SYNC_OK: {len(out)} match(s) en 1H/2H")


if __name__ == "__main__":
    main()
