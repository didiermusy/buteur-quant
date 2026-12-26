from __future__ import annotations

import html
import json
import os
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

ProfilAlerte = Literal["BUTEUR", "PASSEUR", "DECISIF"]
QualiteDonnees = Literal["COMPLET", "DEGRADE_FALLBACK", "INCOMPLET"]


@dataclass
class StatsFenetre:
    minute: int
    score_dom: int
    score_ext: int
    statut: str
    age_secondes: int
    source_score: str = "live"

    joueur_sur_terrain: bool = False
    role_buteur: bool = False
    role_passeur: bool = False
    tireur_penalty: bool = False
    tireur_cpa: bool = False

    tirs_surface: int = 0
    tirs_loin: int = 0
    tirs_cadres: int = 0
    xg_delta: float | None = None
    passes_cles: int = 0
    centres_dangereux: int = 0
    entrees_30m: int = 0
    cibles_tete_dans_surface: int = 0

    siege_equipe: bool = False
    equipe_menee_1_but: bool = False
    preuve_texte: str = ""
    preuve_score_dom: int | None = None
    preuve_score_ext: int | None = None

    cote_indicative: float | None = None
    cote_reelle: float | None = None
    marche_disponible: bool = True

    date_str: str = ""
    match: str = ""
    competition: str = ""
    equipe: str = ""
    joueur: str = ""
    extras: dict[str, Any] = field(default_factory=dict)


@dataclass
class ConfigProfil:
    cote_min: float
    fenetre_min: int = 15
    max_age_sec: int = 120
    ecart_blocage_fin_match: int = 2
    minute_fin_match: int = 75


CONFIG_DEFAUT: dict[ProfilAlerte, ConfigProfil] = {
    "BUTEUR": ConfigProfil(cote_min=1.80),
    "PASSEUR": ConfigProfil(cote_min=2.40),
    "DECISIF": ConfigProfil(cote_min=1.65),
}


def _charger_env_radar(env_path: Path = Path("/home/ubuntu/radar/.env")) -> None:
    if not env_path.exists():
        return
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def envoyer_telegram_alerte(titre: str, message: str, dry_run: bool = False) -> bool:
    _charger_env_radar()
    token = (os.getenv("TELEGRAM_BOT_TOKEN") or os.getenv("BOT_TOKEN") or "").strip()
    chat_id = (os.getenv("TELEGRAM_CHAT_ID") or os.getenv("CHAT_ID") or "").strip()
    if not token or not chat_id:
        print("[TG_FAIL] moteur: missing token/chat_id", flush=True)
        return False

    raw = f"<b>{html.escape(titre)}</b>\n{html.escape(message)}" if titre else html.escape(message)
    raw += "\n\n<a href=\"https://www.winamax.fr/paris-sportifs/live\">👉 Ouvrir Winamax Live</a>"
    if dry_run:
        print(f"[TG_DRY_RUN] {raw}", flush=True)
        return True

    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = urllib.parse.urlencode({
        "chat_id": chat_id,
        "text": raw,
        "parse_mode": "HTML",
        "disable_web_page_preview": "true",
    }).encode("utf-8")

    req = urllib.request.Request(url, data=payload, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return 200 <= resp.status < 300
    except Exception as exc:
        print(f"[TG_FAIL] {exc}", flush=True)
        return False


def ecart_un(s: StatsFenetre) -> bool:
    return abs(s.score_dom - s.score_ext) == 1


def verifier_socle(s: StatsFenetre, cfg: ConfigProfil) -> tuple[bool, str, QualiteDonnees]:
    if s.statut != "EN_COURS":
        return False, "match_non_en_cours", "INCOMPLET"
    if s.age_secondes > cfg.max_age_sec:
        return False, "snapshot_perime", "INCOMPLET"
    if not s.joueur_sur_terrain:
        return False, "joueur_absent_ou_non_confirme", "INCOMPLET"

    if s.preuve_score_dom is not None and s.preuve_score_ext is not None:
        if (s.preuve_score_dom, s.preuve_score_ext) != (s.score_dom, s.score_ext):
            return False, "incoherence_score_preuve", "INCOMPLET"

    ecart = abs(s.score_dom - s.score_ext)
    if s.minute >= cfg.minute_fin_match and ecart >= cfg.ecart_blocage_fin_match:
        return False, "ecart_verrouille_fin_match", "INCOMPLET"

    if not s.marche_disponible or s.cote_reelle is None:
        return False, "cote_reelle_indisponible", "INCOMPLET"
    if s.cote_reelle < cfg.cote_min:
        return False, f"cote_sous_seuil_{cfg.cote_min}", "INCOMPLET"

    has_xg = s.xg_delta is not None
    has_fallback_finition = (s.tirs_surface + s.tirs_cadres) >= 1
    has_fallback_creation = (s.passes_cles + s.centres_dangereux + s.entrees_30m) >= 1

    if has_xg and (has_fallback_finition or has_fallback_creation):
        return True, "ok", "COMPLET"
    if has_fallback_finition or has_fallback_creation:
        return True, "fallback_stats_sans_xg", "DEGRADE_FALLBACK"
    return False, "signaux_insuffisants", "INCOMPLET"


def evaluer_buteur(s: StatsFenetre, cfg: ConfigProfil) -> tuple[bool, list[str]]:
    if not s.role_buteur:
        return False, []
    signaux: list[str] = []
    if s.tirs_surface >= 1:
        signaux.append(f"{s.tirs_surface} tir(s) surface")
    if s.tirs_cadres >= 1:
        signaux.append(f"{s.tirs_cadres} cadré(s)")
    if s.xg_delta is not None and s.xg_delta >= 0.15:
        signaux.append(f"ΔxG +{s.xg_delta:.2f}")
    if s.tireur_penalty:
        signaux.append("penalty actif")
    if s.siege_equipe and (s.score_dom == s.score_ext or ecart_un(s)):
        signaux.append("siège score serré")

    ok = len(signaux) >= 2 and (s.tirs_surface >= 1 or s.tirs_cadres >= 1 or s.tireur_penalty)
    return ok, signaux


def evaluer_passeur(s: StatsFenetre, cfg: ConfigProfil) -> tuple[bool, list[str]]:
    if not s.role_passeur:
        return False, []
    signaux: list[str] = []
    if (s.passes_cles + s.centres_dangereux) >= 2:
        signaux.append(f"{s.passes_cles} passes clés / {s.centres_dangereux} centres")
    if s.entrees_30m >= 2:
        signaux.append(f"{s.entrees_30m} entrées 30m")
    if s.tireur_cpa and s.cibles_tete_dans_surface >= 1:
        signaux.append(f"CPA + {s.cibles_tete_dans_surface} cible(s) tête")
    if s.siege_equipe:
        signaux.append("siège collectif")

    ok = len(signaux) >= 2 and ((s.passes_cles + s.centres_dangereux) >= 1 or s.tireur_cpa)
    return ok, signaux


def evaluer_decisif(s: StatsFenetre, cfg: ConfigProfil) -> tuple[bool, list[str]]:
    if not (s.role_buteur or s.role_passeur):
        return False, []
    finition_ok = (s.tirs_surface >= 1 or s.tirs_cadres >= 1 or s.tireur_penalty)
    creation_ok = ((s.passes_cles + s.centres_dangereux + s.entrees_30m) >= 2 or s.tireur_cpa)
    if not (finition_ok and creation_ok):
        return False, []

    signaux: list[str] = []
    if s.tirs_cadres >= 1 or s.tirs_surface >= 1:
        signaux.append(f"finition {s.tirs_cadres}/{s.tirs_surface + s.tirs_loin}")
    if (s.passes_cles + s.centres_dangereux) >= 1:
        signaux.append(f"création {s.passes_cles}PC/{s.centres_dangereux}CD")
    if s.tireur_cpa:
        signaux.append("CPA actif")
    if s.siege_equipe and abs(s.score_dom - s.score_ext) <= 1:
        signaux.append("rythme/siège serré")
    return len(signaux) >= 2, signaux


class MoteurAlertesUnifie:
    def __init__(
        self,
        etat_path: Path = Path("/home/ubuntu/radar/alertes_emises_v2.json"),
        configs: dict[ProfilAlerte, ConfigProfil] | None = None,
    ) -> None:
        self.etat_path = etat_path
        self.configs = configs or CONFIG_DEFAUT
        self.emises: set[str] = self._charger_etat()

    def _charger_etat(self) -> set[str]:
        if not self.etat_path.exists():
            return set()
        try:
            data = json.loads(self.etat_path.read_text(encoding="utf-8"))
            return set(data.get("cles", []))
        except Exception:
            return set()

    def _sauvegarder_etat(self) -> None:
        self.etat_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.etat_path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"cles": sorted(self.emises)}, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.etat_path)

    def traiter_candidat(
        self,
        profil: ProfilAlerte,
        s: StatsFenetre,
        *,
        shadow_mode: bool = False,
        dry_run_tg: bool = False,
    ) -> dict[str, Any]:
        cfg = self.configs[profil]
        socle_ok, motif_socle, qualite = verifier_socle(s, cfg)
        if not socle_ok:
            return {"emise": False, "profil": profil, "raison": motif_socle, "qualite": qualite}

        if profil == "BUTEUR":
            declenche, preuves = evaluer_buteur(s, cfg)
        elif profil == "PASSEUR":
            declenche, preuves = evaluer_passeur(s, cfg)
        else:
            declenche, preuves = evaluer_decisif(s, cfg)

        if not declenche:
            return {"emise": False, "profil": profil, "raison": "criteres_profil_non_atteints", "qualite": qualite}

        cle = f"{s.date_str}|{s.match}|{s.joueur}|{profil}"
        if cle in self.emises:
            return {"emise": False, "profil": profil, "raison": "deja_emise", "qualite": qualite}

        cote_ind = f"~{s.cote_indicative:.2f}" if s.cote_indicative is not None else "n/a"
        titre = f"[ALERTE {profil}] {s.joueur} ({s.equipe})"
        message = (
            f"{s.competition} • {s.match}\n"
            f"⏱️ {s.minute}' • SCORE {s.score_dom} - {s.score_ext} (source: {s.source_score})\n"
            f"💶 Cote réelle: {s.cote_reelle:.2f} (indicative: {cote_ind})\n"
            f"📊 Data: {qualite} • Fenêtre: {cfg.fenetre_min} min\n"
            f"✅ Preuves: {' • '.join(preuves)}"
        )

        if shadow_mode:
            print(f"[SHADOW_OK] {cle} | {message.replace(chr(10), ' | ')}", flush=True)
            return {"emise": False, "profil": profil, "raison": "shadow_mode", "qualite": qualite, "cle": cle}

        ok_tg = envoyer_telegram_alerte(titre, message, dry_run=dry_run_tg)
        if ok_tg:
            self.emises.add(cle)
            self._sauvegarder_etat()
        return {"emise": ok_tg, "profil": profil, "raison": "envoye" if ok_tg else "tg_fail", "qualite": qualite, "cle": cle}
