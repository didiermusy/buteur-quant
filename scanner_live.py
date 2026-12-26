import re
import unicodedata

def _formater_minute_mt(minute_val, statut_val="", periode_val="", est_termine=False):
    st = str(statut_val or "").upper()
    per = str(periode_val or "").upper()
    m_str = str(minute_val or "").strip()
    if any(k in st for k in ("MT", "MI_TEMPS", "MI-TEMPS", "HT", "HALFTIME", "HALF_TIME", "PAUSE")):
        return "MT"
    if any(k in per for k in ("MT", "MI_TEMPS", "MI-TEMPS", "HT", "HALFTIME", "HALF_TIME")):
        return "MT"
    if m_str in ("45", "45'", "45+", "45+1", "45+2", "45+3", "45+4", "45+5") and not est_termine:
        if any(k in st for k in ("TERMINE", "FINI", "FT", "FULL_TIME", "ENDED", "2E", "2ND")):
            return m_str
        return "MT"
    return m_str


def _post_tg_message(token: str, chat_id: str, text: str, parse_mode: str | None = None):
    import urllib.request, urllib.parse, json
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = {"chat_id": str(chat_id), "text": text, "disable_web_page_preview": True}
    if parse_mode:
        payload["parse_mode"] = parse_mode
    data = urllib.parse.urlencode(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST")
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.loads(resp.read().decode("utf-8"))

import os
import sys
import json
import time
import subprocess
import urllib.request
import urllib.parse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
import moteur_buteur as mb
from pathlib import Path

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
FICHIER_ANALYSES = os.path.join(BASE_DIR, "analyses_buteur.json")
FICHIER_LIVE = os.path.join(BASE_DIR, "live_buteur.json")
FICHIER_HISTO = os.path.join(BASE_DIR, "alertes_radar_histo.json")
FICHIER_BILAN = os.path.join(BASE_DIR, "bilan_lives.json")
DOSSIER_ARCHIVES = os.path.join(BASE_DIR, "archives")

TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
NTFY_TOPIC = os.environ.get("NTFY_TOPIC", "").strip()


def _envoyer_telegram_rapide(message: str, parse_mode: str = "HTML"):
    import os, html, urllib.error
    token = (os.getenv("TELEGRAM_BOT_TOKEN") or os.getenv("BOT_TOKEN") or "").strip()
    chat_id = (os.getenv("TELEGRAM_CHAT_ID") or os.getenv("CHAT_ID") or "").strip()
    if not token or not chat_id:
        env_path = Path("/home/ubuntu/radar/.env")
        if env_path.exists():
            for line in env_path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                k = k.strip()
                v = v.strip().strip('"').strip("'")
                os.environ.setdefault(k, v)
        token = (os.getenv("TELEGRAM_BOT_TOKEN") or os.getenv("BOT_TOKEN") or "").strip()
        chat_id = (os.getenv("TELEGRAM_CHAT_ID") or os.getenv("CHAT_ID") or "").strip()
    if not token or not chat_id:
        return False, "Missing Telegram token/chat_id"
    txt = str(message or "")
    safe_html = txt.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;") if parse_mode == "HTML" else txt
    if "winamax.fr/paris-sportifs/live" not in txt:
        txt += "\n\n👉 Ouvrir Winamax Live : https://www.winamax.fr/paris-sportifs/live"
    if "winamax.fr/paris-sportifs/live" not in safe_html:
        safe_html += "\n\n<a href=\"https://www.winamax.fr/paris-sportifs/live\">👉 Ouvrir Winamax Live</a>" if parse_mode == "HTML" else "\n\n👉 Ouvrir Winamax Live : https://www.winamax.fr/paris-sportifs/live"
    try:
        res = _post_tg_message(token, chat_id, safe_html, parse_mode=parse_mode)
        if isinstance(res, dict) and res.get("ok"):
            return True, "OK"
        return False, str(res)
    except urllib.error.HTTPError as e:
        body = ""
        try:
            body = e.read().decode("utf-8", errors="replace")
        except Exception:
            pass
        if e.code == 400:
            try:
                res2 = _post_tg_message(token, chat_id, txt, parse_mode=None)
                if isinstance(res2, dict) and res2.get("ok"):
                    return True, "OK_PLAIN"
            except Exception as e2:
                return False, f"HTTP Error 400: {e.reason} | fallback err: {e2} | {body[:120]}"
        return False, f"HTTP Error {e.code}: {e.reason} {body[:120]}"
    except Exception as e:
        return False, str(e)

def _archiver_avant_purge(donnees: dict, prefixe: str, date_aujourdhui_str: str):
    """Sauvegarde les matchs des jours précédents dans archives/ avant la purge."""
    if not isinstance(donnees, dict) or not donnees:
        return
    par_mois = {}
    for cle, val in donnees.items():
        if not isinstance(val, dict):
            continue
        d_match = str(val.get("date") or "").strip()
        if d_match and d_match != date_aujourdhui_str:
            parties = d_match.split("/")
            cle_mois = f"{parties[2]}-{parties[1]}" if len(parties) == 3 else "divers"
            par_mois.setdefault(cle_mois, {})[cle] = val

    if not par_mois:
        return
    os.makedirs(DOSSIER_ARCHIVES, exist_ok=True)
    for cle_mois, bloc in par_mois.items():
        chemin_arch = os.path.join(DOSSIER_ARCHIVES, f"{prefixe}_{cle_mois}.json")
        existant = mb.charger_json_local(chemin_arch)
        if not isinstance(existant, dict):
            existant = {}
        existant.update(bloc)
        mb.sauver_json_local(chemin_arch, existant)


def _enrichir_delais_bilan(bilan_path: str, tous_live: dict, date_str: str):
    """Calcule le délai réel (en secondes et minutes) entre l'alerte et l'issue du match."""
    bilan = mb.charger_json_local(bilan_path)
    if not isinstance(bilan, dict) or not bilan:
        return
    modifie = False
    maintenant_ts = time.time()

    for sig, item in bilan.items():
        if not isinstance(item, dict) or not sig.startswith(f"{date_str}|"):
            continue
        ts_debut = float(item.get("ts_debut") or 0.0)
        statut = str(item.get("statut") or "EN_COURS")
        m_key = f"{date_str}|{item.get('match', '')}"
        lv = tous_live.get(m_key, {})

        if statut in ("GAGNE", "PERDU") and ts_debut > 0 and not item.get("ts_resolution"):
            ts_res = float(lv.get("ts_termine") or maintenant_ts) if statut == "PERDU" else maintenant_ts
            delai_sec = max(0, int(ts_res - ts_debut))
            item["ts_resolution"] = ts_res
            item["delai_sec"] = delai_sec
            item["delai_min"] = round(delai_sec / 60.0, 1)
            item["minute_resolution"] = int(lv.get("minute") or item.get("minute_alerte", 0))
            item["score_resolution"] = f"{lv.get('score_dom', 0)} - {lv.get('score_ext', 0)}" if lv else ""
            modifie = True

    if modifie:
        mb.sauver_json_local(bilan_path, bilan)


def _charger_cles_alertes_existantes(histo_path: str) -> set:
    cles = set()
    data = mb.charger_json_local(histo_path)
    items = data.values() if isinstance(data, dict) else (data if isinstance(data, list) else [])
    for it in (items or []):
        if isinstance(it, dict):
            m_nom = str(it.get("match") or "")
            j_nom = str(it.get("joueur") or "")
            cons = str(it.get("tier_initial") or it.get("radar_tier") or it.get("conseil") or "")
            if m_nom or j_nom:
                cles.add(f"{m_nom}|{j_nom}|{cons}")
    return cles



def _persister_alerte_histo(histo_path: str, cle_alerte: str, item: dict) -> None:
    try:
        from datetime import datetime
        import json
        p_h = Path(histo_path)
        data = json.loads(p_h.read_text(encoding="utf-8")) if p_h.exists() else {}
        if not isinstance(data, dict):
            data = {}
        data[cle_alerte] = {
            "date": item.get("date", ""),
            "match": item.get("match", ""),
            "joueur": item.get("joueur", ""),
            "equipe": item.get("equipe", ""),
            "tier": item.get("tier_initial") or item.get("radar_tier") or "",
            "marche_initial": item.get("marche_initial", ""),
            "notifie_le": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }
        p_h.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass

def _notifier_nouvelles_alertes_telegram(bilan_path: str, date_str: str, alertes_deja_vues: set) -> bool:
    bilan = mb.charger_json_local(bilan_path)
    if not isinstance(bilan, dict):
        return False
    nouvelle_alerte = False
    titre = ""
    msg = ""
    for sig, item in bilan.items():
        if not isinstance(item, dict) or not sig.startswith(f"{date_str}|"):
            continue
        if item.get("statut") != "EN_COURS":
            continue
        tier = str(item.get("tier_initial") or item.get("radar_tier") or "")
        if tier not in ("+++", "++"):
            continue
        cle_alerte = f"{item.get('match', '')}|{item.get('joueur', '')}|{tier}"
        if cle_alerte not in alertes_deja_vues:
            tier_lbl = "+++ VERT FONCÉ (SIÈGE)" if tier == "+++" else "++ VERT CLAIR (CONTRE-PIED)"
            _eq = str(item.get('equipe') or item.get('team') or '').strip()
            _j = str(item.get('joueur') or '').strip()
            _j_aff = f"{_j} ({_eq})" if (_eq and _eq.lower() not in _j.lower()) else _j
            titre = f"[{tier_lbl}] {_j_aff} • {item.get('match')}"
            _raw_m = str(item.get('marche_initial') or '').strip()
            _m_up = _raw_m.upper()
            if 'DÉCISIF' in _m_up or 'DECISIF' in _m_up:
                _type_court, _marche_aff = 'DÉCISIF', '⚡ DÉCISIF (Buteur ou Passeur)'
            elif 'PASSEUR' in _m_up or 'PASSE' in _m_up:
                _type_court, _marche_aff = 'PASSEUR', '🅰️ PASSEUR'
            elif 'BUTEUR' in _m_up:
                _type_court, _marche_aff = 'BUTEUR', '🎯 BUTEUR'
            else:
                _type_court, _marche_aff = 'BUTEUR', '🎯 BUTEUR'
            titre = f'[{_type_court}] {titre}'
            preuves = ", ".join((item.get("preuves_initiales") or [])[:3])
            msg = (
                f"Type : <b>{_type_court}</b> ({_marche_aff}) | Score {item.get('score_live_initial', 0)}/100 | "
                f"Cote ~{float(item.get('cote_alerte', 0.0)):.2f}\n"
                f"Min {item.get('minute_alerte', 0)}' ({item.get('score_match_alerte', '0 - 0')}) • {item.get('competition', '')}\n"
                f"Preuves : {preuves}"
            )
        _live_path = Path(bilan_path).parent / "live_buteur.json"
        _tous_l = mb.charger_json_local(str(_live_path)) if _live_path.exists() else {}
        live_match = _tous_l.get(sig) if isinstance(_tous_l, dict) else None
        _nom_j = str(item.get("joueur", "")).strip().lower()
        j_stats = {}
        if isinstance(live_match, dict):
            for row in (live_match.get("classement_live") or []):
                if isinstance(row, dict) and str(row.get("Joueur", "")).strip().lower() == _nom_j:
                    j_stats = row
                    break
        tirs_tot = int(j_stats.get("Tirs Totaux", item.get("tirs_totaux", 0)) or 0)
        tirs_cad = int(j_stats.get("Tirs Cadrés", item.get("tirs_cadres", 0)) or 0)
        delta_10m = int(j_stats.get("Delta Tirs 10m", item.get("delta_tirs_10m", 0)) or 0)
        buts_l = int(j_stats.get("Buts Live", item.get("buts_live", 0)) or 0)
        passes_l = int(j_stats.get("Passes D Live", item.get("passes_d_live", 0)) or 0)
        remplace_l = bool(j_stats.get("Remplacé", item.get("remplace", False)))
        if remplace_l:
            continue
        # === QC_STRICT_TELEGRAM_START ===
        def _norm_nom(v):
            s = unicodedata.normalize("NFKD", str(v or ""))
            s = "".join(ch for ch in s if not unicodedata.combining(ch))
            return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()

        def _to_float(v, d=0.0):
            try:
                return float(v)
            except (TypeError, ValueError):
                return d

        _live_path = Path(bilan_path).parent / "live_buteur.json"
        _tous_l = mb.charger_json_local(str(_live_path)) if _live_path.exists() else {}
        live_match = _tous_l.get(sig) if isinstance(_tous_l, dict) else None

        _nom_j = _norm_nom(item.get("joueur", ""))
        j_stats = {}
        if isinstance(live_match, dict):
            for row in (live_match.get("classement_live") or []):
                if isinstance(row, dict) and _norm_nom(row.get("Joueur", "")) == _nom_j:
                    j_stats = row
                    break
            if not j_stats and _nom_j:
                for row in (live_match.get("classement_live") or []):
                    rn = _norm_nom(row.get("Joueur", "")) if isinstance(row, dict) else ""
                    if rn and (_nom_j in rn or rn in _nom_j):
                        j_stats = row
                        break

        tirs_tot = int(_to_float(j_stats.get("Tirs Totaux", item.get("tirs_totaux", 0))))
        tirs_cad = int(_to_float(j_stats.get("Tirs Cadrés", item.get("tirs_cadres", 0))))
        delta_10m = int(_to_float(j_stats.get("Delta Tirs 10m", item.get("delta_tirs_10m", 0))))
        buts_l = int(_to_float(j_stats.get("Buts Live", item.get("buts_live", 0))))
        passes_l = int(_to_float(j_stats.get("Passes D Live", item.get("passes_d_live", 0))))
        remplace_l = bool(j_stats.get("Remplacé", item.get("remplace", False)))

        # Contexte optionnel (si présent dans item ou live_match)
        equipe_menee = bool(
            item.get("equipe_menee")
            or item.get("menee")
            or (isinstance(live_match, dict) and live_match.get("equipe_menee"))
        )
        minute_al = int(_to_float(item.get("minute_alerte", 0)))
        xg_val = _to_float(j_stats.get("xG", j_stats.get("Créativité xA", item.get("xg", 0.0))))

        # 1) Blocage dur : remplacé ou 0 activité réelle
        if remplace_l:
            continue
        # 2) Fin de match (82e+): exiger fait fort
        if minute_al >= 82 and not (buts_l >= 1 or passes_l >= 1 or (tirs_cad >= 2 and delta_10m >= 1)):
            continue

        # 3) Seuils par tier (avec allègement léger si équipe menée)
        _tier_norm = str(tier or "").strip()
        if _tier_norm == "+++":
            ok_qc = (
                buts_l >= 1
                or passes_l >= 1
                or tirs_cad >= 2
                or (tirs_cad >= 1 and delta_10m >= 1 and (equipe_menee or xg_val >= 0.25))
            )
        else:
            ok_qc = (
                buts_l >= 1
                or passes_l >= 1
                or tirs_cad >= 1
                or (tirs_tot >= 2 and (delta_10m >= 1 or equipe_menee))
            )
        if False:
            continue
        # === QC_STRICT_TELEGRAM_END ===
        titre = locals().get("titre", "")
        msg = locals().get("msg", "")
        titre = locals().get("titre", "")
        msg = locals().get("msg", "")
        if not (str(locals().get("titre", "") or "").strip() or str(locals().get("msg", "") or "").strip()):
            continue
        _tg_txt = ("<b>" + str(titre or "") + "</b>\n\n" + str(msg or "")) if (titre and msg) else (str(msg or titre or "").strip())
        _tg_res = _envoyer_telegram_rapide(_tg_txt)
        if isinstance(_tg_res, tuple):
            envoye_tg, _tg_raison = bool(_tg_res[0]), _tg_res[1]
        else:
            envoye_tg, _tg_raison = bool(_tg_res), ""
        if not envoye_tg:
            print(f"[TG_FAIL] {cle_alerte}: {_tg_raison}", flush=True)
        if envoye_tg:
            alertes_deja_vues.add(cle_alerte)
            _persister_alerte_histo(FICHIER_HISTO, cle_alerte, item)
            nouvelle_alerte = True
        if not envoye_tg and NTFY_TOPIC:
            mb.envoyer_notification_android_ntfy(
                NTFY_TOPIC,
                titre,
                msg,
                priorite="urgent" if tier == "+++" else "high",
            )
    return nouvelle_alerte


def _sync_git_vps():
    """Synchronise les fichiers JSON et archives avec GitHub depuis le VPS."""
    try:
        stashed = subprocess.run(["git", "stash", "push", "-u", "-m", "scanner_auto_sync"], cwd=BASE_DIR, timeout=15, capture_output=True, text=True, check=False)
        did_stash = "No local changes to save" not in (stashed.stdout or "") and stashed.returncode == 0
        subprocess.run(["git", "pull", "--rebase", "origin", "main"], cwd=BASE_DIR, timeout=20, check=False)
        if did_stash:
            subprocess.run(["git", "stash", "pop"], cwd=BASE_DIR, timeout=15, check=False)
        subprocess.run(
            ["git", "add", "-A"],
            cwd=BASE_DIR,
            timeout=10,
            check=False,
        )
        diff = subprocess.run(["git", "diff", "--cached", "--quiet"], cwd=BASE_DIR, timeout=10)
        if diff.returncode != 0:
            subprocess.run(["git", "commit", "-m", "chore(vps): sync live radar & bilan"], cwd=BASE_DIR, timeout=15, check=False)
            subprocess.run(["git", "push", "origin", "main"], cwd=BASE_DIR, timeout=25, check=False)
    except Exception:
        pass


def _interroger_match_espn(cle_m: str, val_a: dict, dt_cible):
    match_nom = val_a.get("match", "")
    comp_nom = val_a.get("competition", "")
    if not match_nom:
        return cle_m, None
    try:
        verdict = mb.recuperer_compos_espn_auto(match_nom, dt_cible, competition_hint=comp_nom)
        return cle_m, verdict
    except Exception:
        return cle_m, None


def executer_cycle_autonome(
    auditer_nouveaux: bool = False,
    persister_disque: bool = False,
    alertes_vues: set = None,
) -> tuple[bool, bool]:
    if alertes_vues is None:
        alertes_vues = _charger_cles_alertes_existantes(FICHIER_HISTO)
    try:
        _hp = Path(BASE_DIR) / "alertes_radar_histo.json"
        if _hp.exists():
            _hdata = json.loads(_hp.read_text(encoding="utf-8"))
            if isinstance(_hdata, dict):
                pass  # ne pas bloquer Telegram sur alertes_radar_histo.json
    except Exception:
        pass

    dt_now = mb.maintenant_fr()
    date_str = dt_now.strftime("%d/%m/%Y")
    dt_cible = dt_now.date()

    tous_a = mb.charger_json_local(FICHIER_ANALYSES)
    tous_l = mb.charger_json_local(FICHIER_LIVE)
    matchs_actifs = False
    modif_a = False
    modif_l = False

    cibles = [
        (cle_m, val_a)
        for cle_m, val_a in list(tous_a.items())
        if isinstance(val_a, dict) and val_a.get("date") == date_str and val_a.get("match")
    ]
    print(f"[RADAR] Date cible={date_str} | cibles_jour={len(cibles)} | alertes_connues={len(alertes_vues)}", flush=True)

    verdicts_par_cle = {}
    if cibles:
        nb_workers = min(8, len(cibles))
        with ThreadPoolExecutor(max_workers=nb_workers) as pool:
            futurs = {
                pool.submit(_interroger_match_espn, cle_m, val_a, dt_cible): cle_m
                for cle_m, val_a in cibles
            }
            for fut in as_completed(futurs):
                cle_m, verdict = fut.result()
                if verdict:
                    verdicts_par_cle[cle_m] = verdict

    for cle_m, val_a in cibles:
        verdict = verdicts_par_cle.get(cle_m)
        if not verdict:
            continue

        match_nom = val_a.get("match", "")
        comp_nom = val_a.get("competition", "")

        if auditer_nouveaux and verdict.get("compos_publiees") and not val_a.get("mode_h60"):
            val_a = mb.appliquer_verdict_compos_sur_analyse(val_a, verdict)
            tous_a[cle_m] = val_a
            modif_a = True

        if not verdict.get("live_events") and not verdict.get("termine"):
            continue

        if not verdict.get("termine"):
            matchs_actifs = True

        m_key = f"{date_str}|{match_nom}"
        ancien_lv = tous_l.get(m_key, {})
        anciens_j = {j.get("Joueur"): j for j in ancien_lv.get("classement_live", []) if isinstance(j, dict)}
        stats_espn = verdict.get("stats_joueurs_live") or {}
        # --- Pont API-Football (prioritaire si dispo) ---
        try:
            _m_live_path = Path(BASE_DIR) / "matchs_live_du_jour.json"
            _fix_dir = Path(BASE_DIR) / "stats_live_fixtures"
            if _m_live_path.exists() and _fix_dir.exists():
                _m_live = json.loads(_m_live_path.read_text(encoding="utf-8"))
                _fid = None
                if isinstance(_m_live, dict):
                    for _k, _v in _m_live.items():
                        if isinstance(_v, dict) and str(_v.get("match", "")).lower() == str(match_nom).lower():
                            _fid = _v.get("fixture_id") or _k
                            break
                elif isinstance(_m_live, list):
                    for _v in _m_live:
                        if isinstance(_v, dict) and str(_v.get("match", "")).lower() == str(match_nom).lower():
                            _fid = _v.get("fixture_id")
                            break
                if _fid:
                    _fp = _fix_dir / f"{_fid}.json"
                    if _fp.exists():
                        _data_af = json.loads(_fp.read_text(encoding="utf-8"))
                        _j_af = _data_af.get("joueurs") or {}
                        if isinstance(_j_af, dict) and _j_af:
                            stats_espn = {**stats_espn, **_j_af}
        except Exception as _e_af:
            print(f"[PONT_AF_WARN] {match_nom}: {_e_af}", flush=True)
        min_live = int(verdict.get("minute_live") or 0)
        sd = int(verdict.get("score_dom") or 0)
        se = int(verdict.get("score_ext") or 0)
        faits = str(verdict.get("faits_match") or "")
        ctx = val_a.get("contexte_match") or {}
        est_over = bool(ctx.get("match_ouvert_over", False))

        classement_pm = (val_a.get("resultat") or {}).get("classement_complet", [])
        classement_live = []
        maintenant_ts = time.time()

        for row in classement_pm:
            nom_j = row.get("Joueur", "")
            if not nom_j:
                continue
            prev_j = anciens_j.get(nom_j, {})
            st_j = {}
            for k_espn, v_espn in stats_espn.items():
                if mb.meme_joueur(nom_j, k_espn):
                    st_j = v_espn
                    break

            buts = int(st_j.get("buts", prev_j.get("Buts Live", 0)))
            passes = int(st_j.get("passes_d", prev_j.get("Passes D Live", 0)))
            tirs_cad = int(st_j.get("tirs_cadres", prev_j.get("Tirs Cadrés", 0)))
            tirs_tot = int(st_j.get("tirs_totaux", prev_j.get("Tirs Totaux", 0)))
            jaunes = int(st_j.get("cartons_jaunes", prev_j.get("Cartons Jaunes", 0)))
            remplace = bool(st_j.get("remplace", prev_j.get("Remplacé", False)))

            prev_tirs = int(prev_j.get("Tirs Totaux", 0))
            ts_dernier_tir = float(prev_j.get("Ts Dernier Tir") or 0.0)
            if tirs_tot > prev_tirs:
                ts_dernier_tir = maintenant_ts

            sc_pm = float(row.get("Score Buteur", 70.0))
            bonus_live = (tirs_cad * 4.5) + (tirs_tot * 1.5) + (passes * 2.0)
            if (maintenant_ts - ts_dernier_tir) <= mb.DUREE_TIR_SIEGE_SEC and ts_dernier_tir > 0:
                bonus_live += 4.0
            sc_live = round(max(1.0, min(99.5, sc_pm + bonus_live)), 1)

            j_live = {
                "Joueur": nom_j,
                "Équipe": row.get("Équipe", ""),
                "Poste": row.get("Poste", ""),
                "Contexte": row.get("Contexte", ""),
                "Score Pré-Match": sc_pm,
                "Score Live": sc_live,
                "Cote Buteur": float(row.get("Cote Buteur") or 0.0),
                "Cote Buteur Live": float(row.get("Cote Buteur") or 0.0),
                "Buts Live": buts,
                "Passes D Live": passes,
                "Tirs Cadrés": tirs_cad,
                "Tirs Totaux": tirs_tot,
                "Cartons Jaunes": jaunes,
                "Remplacé": remplace,
                "Ts Dernier Tir": ts_dernier_tir,
                "Delta Tirs 10m": 1 if tirs_tot > prev_tirs else 0,
                "Match Ouvert": est_over,
                "Penalty Taker": "PEN" in str(row.get("Contexte", "")),
            }
            tier_c, _, marche_c = mb.evaluer_2_radars_live(j_live, min_live, sd, se, faits, match_nom)
            j_live["Conseil Live"] = f"[{tier_c}] {marche_c}" if tier_c else ""
            classement_live.append(j_live)

        classement_live.sort(key=lambda x: x.get("Score Live", 0.0), reverse=True)
        est_termine = bool(verdict.get("termine", False))
        ts_termine = float(ancien_lv.get("ts_termine") or 0.0)
        if est_termine and ts_termine == 0.0:
            ts_termine = maintenant_ts

        tous_l[m_key] = {
            "date": date_str,
            "competition": comp_nom,
            "match": match_nom,
            "minute": min_live,
            "score_dom": sd,
            "score_ext": se,
            "faits_match": faits,
            "buteurs_live": verdict.get("buteurs_live_liste") or [],
            "termine": est_termine,
            "ts_termine": ts_termine,
            "maj_live": dt_now.strftime("%H:%M:%S"),
            "classement_live": classement_live,
        }
        modif_l = True

    mb.synchroniser_radars_et_bilan(
        tous_live=tous_l,
        date_str=date_str,
        histo_path=FICHIER_HISTO,
        bilan_path=FICHIER_BILAN,
        ntfy_topic="",
        cold_start_silencieux=True,
    )
    _enrichir_delais_bilan(FICHIER_BILAN, tous_l, date_str)
    nouvelle_alerte = _notifier_nouvelles_alertes_telegram(FICHIER_BILAN, date_str, alertes_vues)

    if persister_disque or nouvelle_alerte:
        _archiver_avant_purge(tous_a, "archive_analyses", date_str)
        _archiver_avant_purge(tous_l, "archive_live", date_str)
        if modif_a:
            mb.sauver_json_local(FICHIER_ANALYSES, mb.purger_anciens_matchs(tous_a))
        if modif_l:
            mb.sauver_json_local(FICHIER_LIVE, mb.purger_anciens_matchs(tous_l))

    return matchs_actifs, nouvelle_alerte


if __name__ == "__main__":
    vues = set()
    mode_daemon = "--daemon" in sys.argv

    if mode_daemon:
        dernier_sync_git = 0.0
        dernier_audit_compos = 0.0
        while True:
            maintenant = time.time()
            auditer = (maintenant - dernier_audit_compos) >= 120.0
            if auditer:
                dernier_audit_compos = maintenant
            actif, alerte = executer_cycle_autonome(
                auditer_nouveaux=auditer,
                persister_disque=True,
                alertes_vues=vues,
            )
            if alerte or (maintenant - dernier_sync_git) >= 90.0:
                _sync_git_vps()
                dernier_sync_git = time.time()
            time.sleep(10 if actif else 45)
    else:
        debut_run = time.time()
        for i in range(25):
            actif, _ = executer_cycle_autonome(
                auditer_nouveaux=(i == 0),
                persister_disque=(i == 0 or i % 5 == 0 or i == 24),
                alertes_vues=vues,
            )
            if not actif and i > 0:
                break
            if (time.time() - debut_run) > 205:
                executer_cycle_autonome(auditer_nouveaux=False, persister_disque=True, alertes_vues=vues)
                break
            time.sleep(8)
