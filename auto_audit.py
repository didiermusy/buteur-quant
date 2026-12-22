import os
import sys
from datetime import datetime
from zoneinfo import ZoneInfo

BASE_DIR = "/home/ubuntu/radar"
os.chdir(BASE_DIR)
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

env_path = os.path.join(BASE_DIR, ".env")
if os.path.exists(env_path):
    with open(env_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))

import moteur_buteur as mb
import app_buteur as ab

FICHIER_CONFIG = os.path.join(BASE_DIR, "config_buteur.json")
FICHIER_ANALYSES = os.path.join(BASE_DIR, "analyses_buteur.json")

def main():
    tz = ZoneInfo("Europe/Paris")
    dt_now = datetime.now(tz)
    dt_cible = dt_now.date()
    date_str = dt_now.strftime("%d/%m/%Y")

    cfg = mb.charger_json_local(FICHIER_CONFIG) if os.path.exists(FICHIER_CONFIG) else {}
    api_key = (cfg.get("api_key") or os.environ.get("GEMINI_API_KEY") or "").strip()
    gh_tok = (cfg.get("github_token") or os.environ.get("GITHUB_TOKEN") or "").strip()
    gh_repo = (cfg.get("github_repo") or os.environ.get("GITHUB_REPO") or "").strip()
    ligues = cfg.get("ligues_choisies") or None
    modele_ia = cfg.get("modele_ia") or "gemini-3.5-flash-lite"

    if not api_key:
        print(f"[AUTO-AUDIT] Erreur : aucune api_key ({date_str})", flush=True)
        return

    print(f"[AUTO-AUDIT] Démarrage {date_str} ({modele_ia})", flush=True)
    affiches = ab.recuperer_affiches_jour_espn(dt_cible, ligues)
    print(f"[AUTO-AUDIT] {len(affiches)} affiche(s) ESPN", flush=True)
    if not affiches:
        return

    tous_a = mb.charger_json_local(FICHIER_ANALYSES) if os.path.exists(FICHIER_ANALYSES) else {}
    cli = ab.get_gemini_client(api_key)
    if not cli:
        print("[AUTO-AUDIT] Erreur client Gemini", flush=True)
        return

    import prefiltre_ouvert as po
    fixtures_af, af_key, af_quota = po.charger_fixtures_jour(dt_cible)
    print(f"[AUTO-AUDIT] Pré-filtre API-Football : {len(fixtures_af)} fixture(s) du jour", flush=True)

    nb = 0
    for af in affiches:
        cle_m = f"{date_str}|{af['match']}"
        if cle_m in tous_a:
            continue
        if af_key and fixtures_af:
            ok_ouvert, raison = po.est_match_ouvert_api(af['match'], fixtures_af, af_key, af_quota)
            if not ok_ouvert:
                print(f"[AUTO-AUDIT] Pré-filtre rejeté ({raison}) : {af['match']}", flush=True)
                continue
            print(f"[AUTO-AUDIT] Pré-filtre OK ({raison}) : {af['match']}", flush=True)
        try:
            print(f"[AUTO-AUDIT] Audit : {af['match']}", flush=True)
            res_a = ab.executer_audit_ia_match(
                cli, modele_ia, af["match"], af["competition"], date_str, af.get("heure", "")
            )
            ctx = res_a.get("contexte_match") or {}
            if not bool(ctx.get("match_ouvert_over", False)):
                print(f"[AUTO-AUDIT] Ignoré (non ouvert/over) : {af['match']}", flush=True)
                continue
            tous_a[cle_m] = res_a
            mb.sauver_json_local(FICHIER_ANALYSES, tous_a)
            nb += 1
            if gh_tok and gh_repo:
                mb.sync_fichier_vers_github(
                    FICHIER_ANALYSES, "analyses_buteur.json", gh_tok, gh_repo, message_commit=f"audit auto: {cle_m}"
                )
        except Exception as e:
            print(f"[AUTO-AUDIT] Erreur {af['match']} : {e}", flush=True)
            tous_a[cle_m] = {
                        "match": af["match"],
                        "competition": af.get("competition", ""),
                        "date": date_str,
                        "heure": af.get("heure", ""),
                        "statut_audit": "fallback_sans_ia",
                        "erreur_ia": str(e)[:200],
            }
            mb.sauver_json_local(FICHIER_ANALYSES, tous_a)
            nb += 1
            if gh_tok and gh_repo:
                        mb.sync_fichier_vers_github(
                                    FICHIER_ANALYSES, "analyses_buteur.json", gh_tok, gh_repo,
                                    message_commit=f"audit fallback: {cle_m}"
                        )

    print(f"[AUTO-AUDIT] Terminé : {nb} nouveau(x) match(s).", flush=True)

if __name__ == "__main__":
    main()
