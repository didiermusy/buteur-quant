import json
import os
import subprocess
import sys
from datetime import datetime, timezone

MATCHS_PATH = "/home/ubuntu/radar/matchs_live_du_jour.json"
BRIDGE_PATH = "/home/ubuntu/radar/build_pont_apifootball.py"
LOG_PATH = "/home/ubuntu/radar/poll_pont_live.log"
ACTIVE_STATUSES = {"1H", "2H"}
MAX_MATCHES_PER_CYCLE = 14


def log(msg):
    ts = datetime.now(timezone.utc).isoformat()
    line = f"[{ts}] {msg}"
    print(line)
    with open(LOG_PATH, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def main():
    if not os.path.exists(MATCHS_PATH):
        log("SKIP: matchs_live_du_jour.json absent")
        return

    try:
        with open(MATCHS_PATH, "r", encoding="utf-8") as f:
            items = json.load(f)
    except Exception as e:
        log(f"ERR: lecture matchs_live_du_jour.json impossible: {e}")
        sys.exit(1)

    if not isinstance(items, list):
        log("ERR: format matchs_live_du_jour.json invalide (liste attendue)")
        sys.exit(1)

    actives = []
    for it in items:
        if not isinstance(it, dict):
            continue
        fid = it.get("fixture_id")
        status = str(it.get("status") or "").strip().upper()
        if fid and status in ACTIVE_STATUSES:
            actives.append((str(fid), status))

    if not actives:
        log("SKIP: aucun match en 1H/2H")
        return

    if len(actives) > MAX_MATCHES_PER_CYCLE:
        log(f"WARN: {len(actives)} matchs actifs, tronque a {MAX_MATCHES_PER_CYCLE}")
        actives = actives[:MAX_MATCHES_PER_CYCLE]

    for fid, status in actives:
        proc = subprocess.run(
            [sys.executable, BRIDGE_PATH, fid, status],
            capture_output=True,
            text=True,
            timeout=30,
        )
        out = (proc.stdout or proc.stderr or "").strip()
        log(f"fixture={fid} status={status} rc={proc.returncode} {out}")
        if proc.returncode == 0:
            src_json = "/home/ubuntu/radar/stats_joueurs_live_pont.json"
            dst_dir = "/home/ubuntu/radar/stats_live_fixtures"
            dst_json = os.path.join(dst_dir, f"{fid}.json")
            tmp_json = os.path.join(dst_dir, f".{fid}.json.tmp")
            try:
                os.makedirs(dst_dir, exist_ok=True)
                with open(src_json, "rb") as rf, open(tmp_json, "wb") as wf:
                    wf.write(rf.read())
                os.replace(tmp_json, dst_json)
            except Exception as e:
                log(f"WARN: archivage {fid} impossible: {e}")
        if proc.returncode == 4:
            log("STOP: garde-fou quota declenche, cycle interrompu")
            break


if __name__ == "__main__":
    main()
