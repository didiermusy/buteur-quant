#!/usr/bin/env bash
set -u

echo "=== 1. VPS & RESSOURCES ==="
hostname; uptime -p
free -h | awk 'NR==1 || /Mem:|Swap:/'
df -h / /home/ubuntu 2>/dev/null | awk 'NR==1 || !seen[$1]++'

echo -e "\n=== 2. SERVICE TELEGRAM (radar.service) ==="
systemctl is-active radar.service 2>/dev/null || true
systemctl is-enabled radar.service 2>/dev/null || true
systemctl show radar.service -p ActiveState,SubState,MainPID,RestartCount,ExecMainStartTimestamp 2>/dev/null || true

echo -e "\n=== 3. FICHIERS & FRAICHEUR (~/radar) ==="
for f in live_buteur.json analyses_buteur.json adapter_stats_live.py alertes_unifiees.py shadow_alerts.log shadow_cron.log auto_audit.log; do
  p="/home/ubuntu/radar/$f"
  if [ -e "$p" ]; then
    stat -c "%y  %s o  %n" "$p"
  else
    echo "MANQUANT: $p"
  fi
done

echo -e "\n=== 4. VALIDATION JSON & CROISEMENT ==="
/home/ubuntu/radar/venv/bin/python - <<'PY'
import json, re, unicodedata
from pathlib import Path

base = Path("/home/ubuntu/radar")
def norm(s):
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    s = re.sub(r"\b\d{1,2}[/-]\d{1,2}[/-]\d{2,4}\b|\b\d{1,2}\s+\d{1,2}\s+\d{2,4}\b", " ", s)
    s = re.sub(r"\b(fc|cf|sc|ac|afc|sv|rb|sk|tsg)\b", " ", s)
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return " ".join(s.split())

for name in ("live_buteur.json", "analyses_buteur.json"):
    p = base / name
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        print(f"JSON OK: {name} ({len(data)} entrées)")
    except Exception as e:
        print(f"JSON ERR: {name} -> {e}")

try:
    live = json.loads((base / "live_buteur.json").read_text(encoding="utf-8"))
    ana = json.loads((base / "analyses_buteur.json").read_text(encoding="utf-8"))
    ana_keys = {norm(k) for k in ana if isinstance(ana, dict)}
    hits = sum(1 for k, v in live.items() if isinstance(v, dict) and norm(v.get("match") or k.split("|", 1)[-1]) in ana_keys)
    en_cours = sum(1 for v in live.values() if isinstance(v, dict) and not v.get("termine"))
    print(f"CROISEMENT: {hits}/{len(live)} | MATCHS_EN_COURS: {en_cours}")
except Exception as e:
    print(f"CROISEMENT ERR: {e}")
PY

echo -e "\n=== 5. CRONTAB ==="
crontab -l 2>/dev/null || echo "Aucune crontab"

echo -e "\n=== 6. DERNIERS LOGS (SHADOW & SERVICE) ==="
tail -n 5 /home/ubuntu/radar/shadow_cron.log 2>/dev/null || true
echo "--- hors match_non_en_cours ---"
grep -v "match_non_en_cours" /home/ubuntu/radar/shadow_alerts.log 2>/dev/null | tail -n 10 || true
echo "--- journalctl radar.service ---"
journalctl -u radar.service -n 10 --no-pager 2>/dev/null || true
