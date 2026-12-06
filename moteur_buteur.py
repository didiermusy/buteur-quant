import re
import unicodedata


def norm_txt(s: str) -> str:
    if not s:
        return ""
    s = unicodedata.normalize("NFKD", str(s)).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"\s+", " ", s.lower()).strip()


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
        hist_adv = float(notes.get("historique_adversaire") or 7.0)
        mom_eq = float(notes.get("momentum_equipe") or 7.0)

        # Pondération quantitative Buteur (sur 100)
        brut_b = (
            tirs_surf * 2.2
            + xg_90 * 2.4
            + duel_def * 1.1
            + min_att * 1.3
            + forme * 1.2
            + tirs_cad * 1.0
            + mom_eq * 0.8
        )  # Base max ~ 100

        # Pondération quantitative Décisif (Buteur ou Passeur)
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

        # Bonus / Malus contextuels
        bonus_b = 0.0
        bonus_d = 0.0
        tags = []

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

        # Ajustement selon le statut de composition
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