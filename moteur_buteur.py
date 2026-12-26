import os
import re
import json
import time
import base64
import unicodedata
import urllib.request
import urllib.error
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo


def maintenant_fr() -> datetime:
    return datetime.now(ZoneInfo("Europe/Paris")).replace(tzinfo=None)


def norm_txt(s: str) -> str:
    if not s:
        return ""
    s = unicodedata.normalize("NFKD", str(s)).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"\s+", " ", s.lower()).strip()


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

DUREE_MEMOIRE_TIR_SEC = 12 * 60
DUREE_TIR_SIEGE_SEC = 8 * 60


# ==============================================================================
# PERSISTANCE LOCALE + SYNCHRONISATION AUTOMATIQUE GITHUB
# ==============================================================================
def charger_json_local(path: str) -> dict:
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
                return data if isinstance(data, dict) else {}
        except Exception:
            return {}
    return {}


def sauver_json_local(path: str, data: dict):
    tmp_path = f"{path}.tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp_path, path)


def purger_anciens_matchs(d: dict, jours_max: int = 1) -> dict:
    if not isinstance(d, dict) or len(d) <= 5:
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


def sync_fichier_vers_github(
    local_path: str,
    repo_rel_path: str,
    github_token: str,
    github_repo: str,
    branch: str = "main",
    message_commit: str = "",
) -> bool:
    """Pousse un fichier JSON vers GitHub uniquement si son contenu a réellement changé."""
    if not github_token or not github_repo or not os.path.exists(local_path):
        return False
    try:
        with open(local_path, "rb") as f:
            contenu_bytes = f.read()
        contenu_b64 = base64.b64encode(contenu_bytes).decode("ascii")

        api_url = f"https://api.github.com/repos/{github_repo.strip()}/contents/{repo_rel_path.lstrip('/')}"
        headers = {
            "Authorization": f"Bearer {github_token.strip()}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "ButeurQuantPro/2.0",
        }

        sha_existant = None
        req_get = urllib.request.Request(f"{api_url}?ref={branch}", headers=headers, method="GET")
        try:
            with urllib.request.urlopen(req_get, timeout=6) as resp_get:
                meta = json.loads(resp_get.read().decode("utf-8"))
                sha_existant = meta.get("sha")
                distant_b64 = str(meta.get("content", "")).replace("\n", "").replace("\r", "")
                if distant_b64 == contenu_b64:
                    return True
        except urllib.error.HTTPError as e:
            if e.code != 404:
                return False

        payload = {
            "message": message_commit or f"sync(data): {repo_rel_path} [{maintenant_fr().strftime('%d/%m %H:%M')}]",
            "content": contenu_b64,
            "branch": branch,
        }
        if sha_existant:
            payload["sha"] = sha_existant

        req_put = urllib.request.Request(
            api_url,
            data=json.dumps(payload).encode("utf-8"),
            headers={**headers, "Content-Type": "application/json"},
            method="PUT",
        )
        with urllib.request.urlopen(req_put, timeout=8):
            return True
    except Exception:
        return False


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
        with urllib.request.urlopen(req, timeout=5):
            return True
    except Exception:
        return False


# ==============================================================================
# SCORING PRÉ-MATCH & COMPOSITIONS H-60
# ==============================================================================
def analyser_match_buteurs(
    match_nom: str,
    competition: str,
    date_match: str,
    joueurs_bruts: list,
    contexte_match: dict = None,
    mode_h60: bool = False,
) -> dict:
    ctx = contexte_match or {}
    est_over = bool(ctx.get("match_ouvert_over", False))
    est_under = bool(ctx.get("match_ferme_under", False))
    arb_pen = bool(ctx.get("arbitre_strict_penalties", False))
    meteo_bad = bool(ctx.get("meteo_difficile", False))

    classement = []
    for jb in joueurs_bruts or []:
        nom = str(jb.get("nom", "")).strip()
        if not nom:
            continue
        equipe = str(jb.get("equipe", "")).strip()
        poste = str(jb.get("poste", "BU")).strip()
        statut = str(jb.get("statut_compo", "TITULAIRE PROBABLE")).strip().upper()
        notes = jb.get("notes") or {}
        flags = jb.get("flags") or {}

        tirs_surf = float(notes.get("tirs_surface") or 7.0)
        xg_90 = float(notes.get("xg_90") or 7.0)
        duel_def = float(notes.get("duel_defensif") or 7.0)
        min_att = float(notes.get("minutes_attendues") or 8.0)
        forme = float(notes.get("forme_recente") or 7.0)
        tirs_cad = float(notes.get("tirs_cadres_90") or 7.0)
        crea_xa = float(notes.get("creativite_xa") or 6.5)
        passes_cles = float(notes.get("passes_cles") or 6.5)
        qual_serv = float(notes.get("qualite_service") or 7.0)
        imp_match = float(notes.get("importance_match") or 7.5)
        mom_eq = float(notes.get("momentum_equipe") or 7.0)

        brut_b = (
            tirs_surf * 2.2
            + xg_90 * 2.4
            + duel_def * 1.1
            + min_att * 1.3
            + forme * 1.2
            + tirs_cad * 1.0
            + mom_eq * 0.8
        )

        brut_d = (
            xg_90 * 1.8
            + crea_xa * 1.9
            + passes_cles * 1.4
            + min_att * 1.3
            + forme * 1.2
            + qual_serv * 1.1
            + mom_eq * 0.8
            + imp_match * 0.5
        )

        bonus_b, bonus_d, tags = 0.0, 0.0, []
        if flags.get("penalty_taker"):
            bonus_b += 4.2
            bonus_d += 3.5
            tags.append("🎯 PEN")
        if flags.get("cpa_taker"):
            bonus_d += 3.0
            tags.append("📐 CPA")
        if flags.get("domicile_favori") or ctx.get("domicile_favori"):
            bonus_b += 1.5
            bonus_d += 1.5
        if flags.get("jeu_aerien_fort"):
            bonus_b += 1.2
        if flags.get("gardien_adverse_fragile"):
            bonus_b += 1.5
            bonus_d += 1.2
        if est_over:
            bonus_b += 2.5
            bonus_d += 2.8
            tags.append("🔥 OVER")
        if est_under:
            bonus_b -= 4.5
            bonus_d -= 4.0
        if arb_pen and flags.get("penalty_taker"):
            bonus_b += 1.8
        if meteo_bad:
            bonus_b -= 1.5
            bonus_d -= 1.5
        if flags.get("fatigue_europe"):
            bonus_b -= 2.2
            bonus_d -= 2.0
        if flags.get("retour_blessure"):
            bonus_b -= 3.0
            bonus_d -= 2.5
        if flags.get("super_sub"):
            tags.append("🚀 Super-Sub")

        couverture = 85.0
        if any(k in statut for k in ("ABSENT", "FORFAIT", "SUSPENDU", "BLESS")):
            couverture = 0.0
            bonus_b -= 50.0
            bonus_d -= 50.0
        elif "BANC" in statut:
            couverture = 35.0
            bonus_b -= 14.0
            bonus_d -= 12.0
        elif "OFFICIEL" in statut:
            couverture = 100.0
            bonus_b += 1.5
            bonus_d += 1.5

        sc_buteur = round(max(1.0, min(99.5, brut_b + bonus_b)), 1)
        sc_decisif = round(max(1.0, min(99.5, brut_d + bonus_d)), 1)

        justif = str(jb.get("justification_courte") or "").strip()
        ctx_str = (" • ".join(tags) + (" — " if tags and justif else "") + justif).strip()

        classement.append({
            "Joueur": nom,
            "Équipe": equipe,
            "Poste": poste,
            "Statut Compo": statut,
            "Couverture %": couverture,
            "Score Buteur": sc_buteur,
            "Score Décisif": sc_decisif,
            "Cote Buteur": round(float(jb.get("cote_winamax") or 0.0), 2),
            "Cote Décisif": round(float(jb.get("cote_decisif") or 0.0), 2),
            "Contexte": ctx_str,
        })

    classement.sort(key=lambda x: (x["Score Buteur"], x["Score Décisif"]), reverse=True)
    for idx, row in enumerate(classement, 1):
        row["Rang"] = idx

    return {
        "match": match_nom,
        "competition": competition,
        "date": date_match,
        "mode_h60": bool(mode_h60),
        "classement_complet": classement,
    }


def meme_joueur(n_ref: str, n_espn: str) -> bool:
    a, b = norm_txt(n_ref), norm_txt(n_espn)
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


# ==============================================================================
# COLLECTE DONNÉES DIRECT ESPN (COMPOS H-60 + STATS & ÉVÉNEMENTS LIVE)
# ==============================================================================
_CACHE_ESPN_SB: dict[str, tuple[float, dict]] = {}


def espn_scoreboard_json(slug: str, date_iso: str, timeout: float = 4.0) -> dict:
    cle = f"{slug}_{date_iso}"
    maintenant = time.time()
    entree = _CACHE_ESPN_SB.get(cle)
    if entree and (maintenant - entree[0]) < 20.0:
        return entree[1]
    url = f"https://espn-relay.didiermusy40600.workers.dev/apis/site/v2/sports/soccer/{slug}/scoreboard?dates={date_iso}"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = json.loads(r.read().decode("utf-8"))
    _CACHE_ESPN_SB[cle] = (maintenant, data)
    return data


def recuperer_compos_espn_auto(match_nom: str, dt_cible: date, competition_hint: str = "") -> dict | None:
    parties = [p.strip() for p in re.split(r"\s+-\s+|\s+vs\s+", match_nom, flags=re.I) if p.strip()]
    if len(parties) < 2:
        return None
    h_n, a_n = norm_txt(parties[0]), norm_txt(parties[1])
    date_iso = dt_cible.strftime("%Y%m%d")
    ligues_ordonnees = sorted(
        LIGUES_ESPN_BUTEUR,
        key=lambda item: 0 if competition_hint and item[1].lower() == competition_hint.strip().lower() else 1,
    )
    for slug, _ in ligues_ordonnees:
        try:
            data = espn_scoreboard_json(slug, date_iso, timeout=4.0)
            for ev in data.get("events", []):
                comp = ev.get("competitions", [{}])[0]
                comps = comp.get("competitors", [])
                home = next((c["team"]["displayName"] for c in comps if c.get("homeAway") == "home"), "")
                away = next((c["team"]["displayName"] for c in comps if c.get("homeAway") == "away"), "")
                if (h_n in norm_txt(home) or norm_txt(home) in h_n) and (a_n in norm_txt(away) or norm_txt(away) in a_n):
                    ev_id = ev.get("id")
                    st_type = (comp.get("status") or {}).get("type", {})
                    min_live = int(re.sub(r"\D", "", str((comp.get("status") or {}).get("displayClock", "0"))[:3]) or 0)
                    sd = int(next((c.get("score", 0) for c in comps if c.get("homeAway") == "home"), 0) or 0)
                    se = int(next((c.get("score", 0) for c in comps if c.get("homeAway") == "away"), 0) or 0)

                    url_sum = f"https://espn-relay.didiermusy40600.workers.dev/apis/site/v2/sports/soccer/{slug}/summary?event={ev_id}"
                    req_s = urllib.request.Request(url_sum, headers={"User-Agent": "Mozilla/5.0"})
                    with urllib.request.urlopen(req_s, timeout=4.5) as rs:
                        sum_data = json.loads(rs.read().decode("utf-8"))

                    tits, remps = [], []
                    stats_j = {}
                    roster_present = False
                    for r_team in sum_data.get("rosters", []):
                        for ent in r_team.get("roster", []):
                            nm_p = (ent.get("athlete") or {}).get("displayName", "")
                            if not nm_p:
                                continue
                            roster_present = True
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
                                "remplace": bool(ent.get("subbedOut") is True),
                            }

                    buteurs_chronologie = []
                    all_details = list(comp.get("details") or []) + list(sum_data.get("keyEvents") or [])
                    for det in all_details:
                        txt_d = str((det.get("type") or {}).get("text", "")).lower()
                        clk_d = str((det.get("clock") or {}).get("displayValue", "")).strip()
                        aths = det.get("athletesInvolved") or det.get("participants") or []

                        # Détection fiable du joueur réellement sorti uniquement si le roster n'a pas déjà tranché
                        if "substitution" in txt_d and aths and not roster_present:
                            nm_sorti = ""
                            for raw_s in aths:
                                role_s = str(raw_s.get("role") or (raw_s.get("type") or {}).get("text") or "").lower()
                                if "out" in role_s or "off" in role_s:
                                    ath_o = raw_s.get("athlete") if isinstance(raw_s.get("athlete"), dict) else raw_s
                                    nm_sorti = (ath_o or {}).get("displayName", "")
                                    break
                            if nm_sorti:
                                stats_j.setdefault(nm_sorti, {"buts": 0, "passes_d": 0, "tirs_cadres": 0, "tirs_totaux": 0, "cartons_jaunes": 0, "remplace": True})
                                stats_j[nm_sorti]["remplace"] = True

                        for idx_a, raw_a in enumerate(aths):
                            ath = raw_a.get("athlete") if isinstance(raw_a.get("athlete"), dict) else raw_a
                            nm_a = (ath or {}).get("displayName", "")
                            if not nm_a:
                                continue
                            if "goal" in txt_d or "penalty" in txt_d:
                                stats_j.setdefault(nm_a, {"buts": 0, "passes_d": 0, "tirs_cadres": 0, "tirs_totaux": 0, "cartons_jaunes": 0, "remplace": False})
                                if idx_a == 0:
                                    stats_j[nm_a]["buts"] = max(stats_j[nm_a]["buts"], 1)
                                    lbl_b = f"⚽ {nm_a} ({clk_d})" if clk_d else f"⚽ {nm_a}"
                                    if lbl_b not in buteurs_chronologie:
                                        buteurs_chronologie.append(lbl_b)
                                else:
                                    stats_j[nm_a]["passes_d"] = max(stats_j[nm_a]["passes_d"], 1)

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


def appliquer_verdict_compos_sur_analyse(val_analyse: dict, verdict_compo: dict) -> dict:
    tits = [norm_txt(x) for x in verdict_compo.get("titulaires", []) if x]
    remps = [norm_txt(x) for x in verdict_compo.get("remplacants", []) if x]
    abss = [norm_txt(x) for x in verdict_compo.get("absents", []) if x]
    if not tits:
        return val_analyse
    jb_maj = []
    for jb in val_analyse.get("joueurs_bruts", []):
        j_cop = dict(jb)
        nom_raw = str(j_cop.get("nom", "") or "")
        nj = norm_txt(nom_raw)
        if "/" in nom_raw or "autre profil offensif" in nj.lower():
            continue
        toks = [t for t in nj.split() if len(t) >= 3]
        if any(nj in a or a in nj or (toks and toks[-1] in a) for a in abss):
            j_cop["statut_compo"] = "ABSENT"
        elif any(nj in r or r in nj or (toks and toks[-1] in r) for r in remps):
            j_cop["statut_compo"] = "BANC"
        elif any(nj in t or t in nj or (toks and toks[-1] in t) for t in tits):
            j_cop["statut_compo"] = "TITULAIRE OFFICIEL"
        else:
            continue
        jb_maj.append(j_cop)
    res_calc = analyser_match_buteurs(
        match_nom=val_analyse["match"],
        competition=val_analyse["competition"],
        date_match=val_analyse["date"],
        joueurs_bruts=jb_maj,
        contexte_match=val_analyse.get("contexte_match") or {},
        mode_h60=True,
    )
    res_calc["source_compo"] = verdict_compo.get("source", "ESPN / Web")
    res_calc["heure"] = val_analyse.get("heure", "")
    nv = dict(val_analyse)
    nv["joueurs_bruts"] = jb_maj
    nv["resultat"] = res_calc
    nv["maj"] = maintenant_fr().strftime("%H:%M")
    return nv


# ==============================================================================
# ÉVALUATION RADARS LIVE (+++ VERT FONCÉ / ++ VERT CLAIR) — VERROUS RENFORCÉS
# ==============================================================================
def evaluer_2_radars_live(
    j: dict,
    minute: int,
    score_dom: int,
    score_ext: int,
    faits_match: str = "",
    match_nom: str = "",
) -> tuple[str, list, str]:
    if bool(j.get("Remplacé", False)):
        return "", [], ""
    if int(j.get("Cartons Jaunes", 0)) >= 1:
        return "", [], ""

    sc_live = float(j.get("Score Live", 0.0))
    sc_pm = float(j.get("Score Pré-Match", 0.0))
    buts = int(j.get("Buts Live", 0))
    passes = int(j.get("Passes D Live", 0))
    crea_xa = float(j.get("Créativité xA", 6.5))
    tirs_cad = int(j.get("Tirs Cadrés", 0))
    tirs_tot = int(j.get("Tirs Totaux", 0))
    ts_tir = float(j.get("Ts Dernier Tir") or 0.0)
    ecoule_tir = (time.time() - ts_tir) if ts_tir > 0 else 99999.0

    tir_recent_12m = (int(j.get("Delta Tirs 10m", 0)) >= 1) or (ecoule_tir <= DUREE_MEMOIRE_TIR_SEC)
    tir_recent_8m = (int(j.get("Delta Tirs 10m", 0)) >= 1) or (ecoule_tir <= DUREE_TIR_SIEGE_SEC)

    cote_live = float(j.get("Cote Buteur Live") or j.get("Cote Buteur") or 0.0)
    est_over = bool(j.get("Match Ouvert", False))
    est_pen = bool(j.get("Penalty Taker", False))

    if buts >= 1 and (crea_xa < 8.8 or passes >= 1):
        return "", [], ""

    def _choisir_marche_conseille(buts_v, passes_v, crea_xa_v, tirs_cad_v, cote_v, tir_12m, tir_8m):
        b = int(buts_v or 0)
        pa = int(passes_v or 0)
        xa = float(crea_xa_v or 0.0)
        sot = int(tirs_cad_v or 0)
        cote = float(cote_v or 0.0)
        recent_ok = bool(tir_12m) or bool(tir_8m)
        # 1. Déjà passeur sans but : pas de relance BUTEUR incohérente avec _est_alerte_gagnee
        if pa >= 1 and b == 0:
            return "", "skip_assist_no_goal"
        # 2. Déjà buteur sans passe : si xa très fort, on peut envisager PASSEUR ; sinon pas de doublon
        if b >= 1 and pa == 0:
            if xa >= 8.8:
                return "🅰️ PASSEUR", "goal_high_xa_to_assist"
            return "", "skip_goal_low_xa"
        # 3. Profil créateur pur sans tir cadré ni passe D
        if xa >= 9.0 and sot == 0 and pa == 0:
            return "🅰️ PASSEUR", "creator_no_sot"
        # 4. Compromis DÉCISIF : cote live >= 2.35, < 2 tirs cadrés, avec preuve de vie (xa ou tir récent)
        if sot < 2 and cote >= 2.35 and (xa >= 5.0 or recent_ok):
            return "⚡ DÉCISIF (Buteur ou Passeur)", "decisive_value_volume"
        # 5. Repli standard
        return "🎯 BUTEUR", "fallback_buteur"
    marche_conseille, _motif_marche = _choisir_marche_conseille(
        buts, passes, crea_xa, tirs_cad, cote_live, tir_recent_12m, tir_recent_8m
    )
    if not marche_conseille:
        return "", [], ""

    parties = [p.strip() for p in re.split(r"\s+-\s+|\s+vs\s+", str(match_nom or ""), flags=re.I) if p.strip()]
    eq_j = norm_txt(j.get("Équipe", ""))
    equipe_menee = False
    if len(parties) >= 2 and eq_j:
        h_n, a_n = norm_txt(parties[0]), norm_txt(parties[1])
        if (eq_j in h_n or h_n in eq_j) and score_dom < score_ext:
            equipe_menee = True
        elif (eq_j in a_n or a_n in eq_j) and score_ext < score_dom:
            equipe_menee = True

    sup_num = "rouge" in faits_match.lower()
    siege_actif = "siège" in faits_match.lower()

    preuves = []
    if tir_recent_8m:
        preuves.append("⚡ Tir très récent (< 8 min)")
    elif tir_recent_12m:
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
    condition_siege_forte = (tirs_cad >= 2) or (sc_live >= 96.5 and tirs_cad >= 1 and tir_recent_8m)
    if 25 <= minute <= 72 and sc_live >= 93.0 and condition_siege_forte and cote_ok_ppp and len(preuves) >= 3:
        return "+++", preuves, marche_conseille

    cote_ok_pp = (cote_live == 0.0 or cote_live >= 2.30)
    if 35 <= minute <= 70 and sc_pm >= 82.0 and (equipe_menee or sup_num) and tirs_cad >= 1 and cote_ok_pp and len(preuves) >= 3:
        return "++", preuves, marche_conseille

    return "", preuves, marche_conseille


def _est_alerte_gagnee(marche_str: str, buts: int, passes: int) -> bool:
    m = str(marche_str or "").upper()
    if "PASSEUR" in m and "DÉCISIF" not in m and "DECISIF" not in m:
        return passes >= 1
    if "DÉCISIF" in m or "DECISIF" in m:
        return (buts + passes) >= 1
    return buts >= 1


# ==============================================================================
# CYCLE CENTRALISÉ : ANTI-RAFALE 4 VERROUS + RELAIS PAR ÉQUIPE + BILAN AUTO
# ==============================================================================
def _envoyer_telegram_moteur(titre: str, message: str) -> None:
    from pathlib import Path
    import html, urllib.parse
    token = (os.getenv("TELEGRAM_BOT_TOKEN") or os.getenv("BOT_TOKEN") or "").strip()
    chat_id = (os.getenv("TELEGRAM_CHAT_ID") or os.getenv("CHAT_ID") or "").strip()
    if not token or not chat_id:
        env_path = Path("/home/ubuntu/radar/.env")
        if env_path.exists():
            for line in env_path.read_text(encoding="utf-8").splitlines():
                s = line.strip()
                if not s or s.startswith("#") or "=" not in s:
                    continue
                k, v = s.split("=", 1)
                k, v = k.strip(), v.strip().strip('"').strip("'")
                os.environ.setdefault(k, v)
            token = (os.getenv("TELEGRAM_BOT_TOKEN") or os.getenv("BOT_TOKEN") or "").strip()
            chat_id = (os.getenv("TELEGRAM_CHAT_ID") or os.getenv("CHAT_ID") or "").strip()
    if not token or not chat_id:
        print("[TG_FAIL] moteur: missing token/chat_id", flush=True)
        return
    raw = f"<b>{html.escape(titre)}</b>\n{html.escape(message)}" if titre else html.escape(message)
    raw += "\n\n<a href=\"https://www.winamax.fr/paris-sportifs/live\">👉 Ouvrir Winamax Live</a>"
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    data = urllib.parse.urlencode({
        "chat_id": chat_id,
        "text": raw,
        "parse_mode": "HTML",
        "disable_web_page_preview": "true",
    }).encode("utf-8")
    try:
        req = urllib.request.Request(url, data=data, method="POST")
        with urllib.request.urlopen(req, timeout=15) as resp:
            out = json.loads(resp.read().decode("utf-8"))
        if out.get("ok"):
            print(f"[TG_OK] moteur: {titre}", flush=True)
        else:
            print(f"[TG_FAIL] moteur: {out}", flush=True)
    except Exception as e:
        print(f"[TG_FAIL] moteur: {e}", flush=True)

def synchroniser_radars_et_bilan(
    tous_live: dict,
    date_str: str,
    histo_path: str,
    bilan_path: str,
    ligues_choisies: list = None,
    ntfy_topic: str = "",
    cold_start_silencieux: bool = False,
) -> tuple[list, int]:
    histo = charger_json_local(histo_path)
    bilan = charger_json_local(bilan_path)
    histo_avant = json.dumps(histo, sort_keys=True)
    bilan_avant = json.dumps(bilan, sort_keys=True)

    maintenant_ts = time.time()
    heure_now_str = maintenant_fr().strftime("%H:%M")
    filtre_l = set(ligues_choisies) if ligues_choisies else set(TOUS_NOMS_LIGUES)

    stats_live_index: dict[str, dict] = {}
    match_meta_index: dict[str, dict] = {}
    for lv in tous_live.values():
        if lv.get("date") != date_str:
            continue
        m_key = f"{date_str}|{lv['match']}"
        match_meta_index[m_key] = lv
        for j in lv.get("classement_live", []):
            sig_j = f"{date_str}|{lv['match']}|{j['Joueur']}"
            stats_live_index[sig_j] = j

    equipes_occupees: set[tuple[str, str]] = set()
    for sig, meta in list(histo.items()):
        if not sig.startswith(f"{date_str}|"):
            continue
        m_key = f"{date_str}|{meta.get('match', '')}"
        lv = match_meta_index.get(m_key)
        j_stat = stats_live_index.get(sig)

        buts = int((j_stat or {}).get("Buts Live", meta.get("buts_finaux", 0)))
        passes = int((j_stat or {}).get("Passes D Live", meta.get("passes_finales", 0)))
        remplace = bool((j_stat or {}).get("Remplacé", meta.get("remplace", False)))
        est_termine = bool((lv or {}).get("termine", False))
        ts_fin = float((lv or {}).get("ts_termine") or 0.0)

        _marche_eff = (str(meta.get("marche_initial") or "").strip() or str(meta.get("marche_conseille") or "").strip() or "🎯 BUTEUR")
        if not str(meta.get("marche_initial") or "").strip():
            meta["marche_initial"] = _marche_eff
        gagne = _est_alerte_gagnee(_marche_eff, buts, passes)
        meta["buts_finaux"] = buts
        meta["passes_finales"] = passes
        meta["remplace"] = remplace

        if gagne:
            meta["statut"] = "GAGNE"
            meta["heure_resolution"] = meta.get("heure_resolution") or heure_now_str
        elif est_termine:
            if ts_fin > 0 and (maintenant_ts - ts_fin) < 600 and "PASSE" in str(meta.get("marche_initial", "")).upper():
                meta["statut"] = "VERIF_FINALE"
            else:
                meta["statut"] = "PERDU"
                meta["heure_resolution"] = meta.get("heure_resolution") or heure_now_str
        elif remplace:
            meta["statut"] = "SORTI_ATTENTE_FT"
        else:
            meta["statut"] = "EN_COURS"
            eq_norm = norm_txt(meta.get("equipe", ""))
            if eq_norm:
                equipes_occupees.add((meta.get("match", ""), eq_norm))

        if sig in bilan:
            bilan[sig]["statut"] = "GAGNE" if meta["statut"] == "GAGNE" else ("PERDU" if meta["statut"] == "PERDU" else "EN_COURS")
            bilan[sig]["buts_finaux"] = buts
            bilan[sig]["passes_finales"] = passes
            bilan[sig]["remplace"] = remplace
            if meta.get("heure_resolution"):
                bilan[sig]["heure_resolution"] = meta["heure_resolution"]

    candidats_nouveaux = []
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
            if bool(j.get("Remplacé", False)) or int(j.get("Cartons Jaunes", 0)) >= 1:
                continue
            sig = f"{date_str}|{lv['match']}|{j['Joueur']}"
            tier, preuves, marche_c = evaluer_2_radars_live(j, m_cur, sd, se, faits, lv.get("match", ""))
            if not tier:
                continue

            if sig in histo:
                meta_ex = histo[sig]
                if meta_ex.get("statut") == "EN_COURS" and meta_ex.get("tier_initial") == "++" and tier == "+++":
                    meta_ex["tier_initial"] = "+++"
                    meta_ex["preuves_initiales"] = preuves
                    meta_ex["upgrade_ts"] = maintenant_ts
                    if sig in bilan:
                        bilan[sig]["radar_tier"] = "+++"
                    if ntfy_topic and not cold_start_silencieux:
                        envoyer_notification_android_ntfy(
                            ntfy_topic,
                            f"[UPGRADE +++ SIEGE] {j['Joueur']} - {lv['match']}",
                            f"{marche_c} | Score {j['Score Live']}/100 | Cote ~{j['Cote Buteur Live']:.2f} (Min {m_cur}')",
                            priorite="urgent",
                        )
                        if not cold_start_silencieux and not meta_ex.get("tg_upgrade_sent"):
                            meta_ex["tg_upgrade_sent"] = True
                            _envoyer_telegram_moteur(
                                f"[UPGRADE +++ SIEGE] {j['Joueur']} - {lv['match']}",
                                f"{marche_c} | Score {j['Score Live']}/100 | Cote ~{j['Cote Buteur Live']:.2f} (Min {n_cur})",
                            )
                continue

            candidats_nouveaux.append({
                "sig": sig,
                "tier": tier,
                "preuves": preuves,
                "marche_c": marche_c,
                "j": j,
                "lv": lv,
                "m_cur": m_cur,
                "sd": sd,
                "se": se,
            })

    candidats_nouveaux.sort(
        key=lambda x: (1 if x["tier"] == "+++" else 0, float(x["j"].get("Score Live", 0.0))),
        reverse=True,
    )

    nb_notifs_envoyees = 0
    for cand in candidats_nouveaux:
        if nb_notifs_envoyees >= 2:
            break
        lv = cand["lv"]
        j = cand["j"]
        eq_norm = norm_txt(j.get("Équipe", ""))
        cle_eq = (lv["match"], eq_norm)
        if eq_norm and cle_eq in equipes_occupees:
            continue

        sig = cand["sig"]
        cote_snap = round(float(j.get("Cote Buteur Live") or j.get("Cote Buteur") or 2.20), 2)
        nouvelle_entree = {
            "sig": sig,
            "date": date_str,
            "competition": lv.get("competition", ""),
            "match": lv["match"],
            "joueur": j["Joueur"],
            "equipe": j.get("Équipe", ""),
            "radar_tier": cand["tier"],
            "tier_initial": cand["tier"],
            "marche_initial": (str(cand.get("marche_c") or "").strip() or ("⚡ DÉCISIF" if "DÉCISIF" in str(j.get("Conseil Live") or "").upper() else ("🅰️ PASSEUR" if "PASSEUR" in str(j.get("Conseil Live") or "").upper() else "🎯 BUTEUR"))),
            "preuves_initiales": cand["preuves"],
            "score_live_initial": float(j.get("Score Live", 0.0)),
            "score_pm": float(j.get("Score Pré-Match", 0.0)),
            "cote_alerte": cote_snap,
            "minute_alerte": cand["m_cur"],
            "score_match_alerte": f"{cand['sd']} - {cand['se']}",
            "ts_debut": maintenant_ts,
            "heure_debut": heure_now_str,
            "statut": "EN_COURS",
            "buts_finaux": int(j.get("Buts Live", 0)),
            "passes_finales": int(j.get("Passes D Live", 0)),
            "remplace": False,
        }
        histo[sig] = nouvelle_entree
        bilan[sig] = dict(nouvelle_entree)
        if eq_norm:
            equipes_occupees.add(cle_eq)
        nb_notifs_envoyees += 1

        if ntfy_topic and not cold_start_silencieux:
            tier_lbl = "+++ VERT FONCE (SIEGE)" if cand["tier"] == "+++" else "++ VERT CLAIR (CONTRE-PIED)"
            titre_n = f"[{tier_lbl}] {j['Joueur']} - {lv['match']}"
            msg_n = (
                f"{cand['marche_c']} | Score {j['Score Live']}/100 | Cote ~{cote_snap:.2f}\n"
                f"Min {cand['m_cur']}' ({cand['sd']}-{cand['se']}) - {lv.get('competition', '')}\n"
                f"Preuves: {', '.join(cand['preuves'][:3])}"
            )
            envoyer_notification_android_ntfy(
                ntfy_topic,
                titre_n,
                msg_n,
                priorite="urgent" if cand["tier"] == "+++" else "high",
            )
            if not cold_start_silencieux:
                _envoyer_telegram_moteur(titre_n, msg_n)

    alertes_vivantes = []
    for sig, meta in histo.items():
        if not sig.startswith(f"{date_str}|"):
            continue
        if meta.get("statut") != "EN_COURS":
            continue
        if meta.get("competition") not in filtre_l:
            continue
        m_key = f"{date_str}|{meta.get('match', '')}"
        lv = match_meta_index.get(m_key, {})
        j_stat = stats_live_index.get(sig, {})

        ecoule_sec = max(0, int(maintenant_ts - float(meta.get("ts_debut", maintenant_ts))))
        mins = ecoule_sec // 60
        age_lbl = f"🆕 À l'instant ({meta.get('heure_debut', '')})" if mins == 0 else f"🕒 Tombée à {meta.get('heure_debut', '')} (il y a {mins} min)"

        alertes_vivantes.append({
            "sig_alerte": sig,
            "radar_tier": meta.get("tier_initial", "++"),
            "ts_debut": float(meta.get("ts_debut", maintenant_ts)),
            "heure_debut": meta.get("heure_debut", ""),
            "age_label": age_lbl,
            "match": meta.get("match", ""),
            "competition": meta.get("competition", ""),
            "Joueur": meta.get("joueur", ""),
            "Équipe": meta.get("equipe", ""),
            "Score Live": float(j_stat.get("Score Live") or meta.get("score_live_initial", 90.0)),
            "Cote Buteur Live": float(j_stat.get("Cote Buteur Live") or meta.get("cote_alerte", 2.20)),
            "minute": int(lv.get("minute") or meta.get("minute_alerte", 0)),
            "score_match": f"{lv.get('score_dom', 0)} - {lv.get('score_ext', 0)}" if lv else meta.get("score_match_alerte", "0 - 0"),
            "preuves_ultra": meta.get("preuves_initiales") or [],
            "marche_conseille": (str(meta.get("marche_initial") or "").strip() or "🎯 BUTEUR"),
            "Match Ouvert": bool(j_stat.get("Match Ouvert", False)),
            "Penalty Taker": bool(j_stat.get("Penalty Taker", False)),
        })

    alertes_vivantes.sort(key=lambda x: x.get("ts_debut", 0.0), reverse=True)

    histo_clean = purger_anciens_matchs(histo, jours_max=7)
    bilan_clean = purger_anciens_matchs(bilan, jours_max=30)
    if json.dumps(histo_clean, sort_keys=True) != histo_avant:
        sauver_json_local(histo_path, histo_clean)
    if json.dumps(bilan_clean, sort_keys=True) != bilan_avant:
        sauver_json_local(bilan_path, bilan_clean)

    return alertes_vivantes, nb_notifs_envoyees


def _espn_via_relay(url: str, timeout: float = 5.0):
    relay = os.environ.get("ESPN_RELAY_URL", "").strip()
    if not relay:
        return None
    sep = "&" if "?" in relay else "?"
    target = f"{relay}{sep}url={urllib.parse.quote(url, safe='')}"
    req = urllib.request.Request(target, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))

def recuperer_live_fallback(match_nom: str, dt_cible, competition_hint: str = ""):
    nom_l = (match_nom or "").strip().lower()
    for fname in ("live_buteur.json", "bilan_lives.json"):
        fp = os.path.join(os.path.dirname(os.path.abspath(__file__)), fname)
        if os.path.exists(fp):
            try:
                with open(fp, "r", encoding="utf-8") as f:
                    data = json.load(f)
                items = data.items() if isinstance(data, dict) else enumerate(data)
                for _, v in items:
                    if isinstance(v, dict) and nom_l and nom_l in str(v.get("match", "")).lower():
                        return v
            except Exception:
                pass

    api_key = os.environ.get("FOOTBALL_DATA_API_KEY", "").strip()
    if not api_key:
        return None

    date_iso = dt_cible.strftime("%Y-%m-%d") if hasattr(dt_cible, "strftime") else str(dt_cible)
    url = f"https://api.football-data.org/v4/matches?dateFrom={date_iso}&dateTo={date_iso}"
    req = urllib.request.Request(url, headers={"X-Auth-Token": api_key, "User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req, timeout=6.0) as r:
            payload = json.loads(r.read().decode("utf-8"))
    except Exception:
        return None

    parties = [x.strip().lower() for x in re.split(r"\s+-\s+|\s+vs\s+", match_nom or "", flags=re.I) if x.strip()]
    if len(parties) < 2:
        return None

    for m in payload.get("matches", []):
        home = ((m.get("homeTeam") or {}).get("name") or "").lower()
        away = ((m.get("awayTeam") or {}).get("name") or "").lower()
        if (parties[0] in home or home in parties[0]) and (parties[1] in away or away in parties[1]):
            status = (m.get("status") or "").upper()
            score = (m.get("score") or {}).get("fullTime") or {}
            goals = []
            for g in m.get("goals", []) or []:
                sc = ((g.get("scorer") or {}).get("name") or "").strip()
                mn = g.get("minute")
                if sc:
                    goals.append(f"⚽ {sc} ({mn}')" if mn is not None else f"⚽ {sc}")
            return {
                "compos_publiees": True,
                "source": "Football-Data Fallback",
                "titulaires": [],
                "remplacants": [],
                "absents": [],
                "live_events": status in ("IN_PLAY", "PAUSED", "FINISHED"),
                "termine": status == "FINISHED",
                "minute_live": m.get("minute") or 0,
                "score_dom": int(score.get("home") or 0),
                "score_ext": int(score.get("away") or 0),
                "faits_match": status,
                "buteurs_live_liste": goals,
                "stats_joueurs_live": {},
            }
    try:
        fb = recuperer_live_fallback(match_nom, dt_cible, competition_hint)
        if fb:
            return fb
    except Exception:
        pass
    return None
