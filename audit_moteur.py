import json
from pathlib import Path
import pandas as pd
import streamlit as st

def afficher_audit_moteur_predictif(chemin_bilan: str = "/home/ubuntu/radar/bilan_lives.json"):
    st.markdown("## Audit complet du moteur prédictif")
    p = Path(chemin_bilan)
    if not p.exists():
        st.warning(f"Fichier introuvable : {chemin_bilan}")
        return

    with open(p, "r", encoding="utf-8") as f:
        raw = json.load(f)

    if not raw or not isinstance(raw, dict):
        st.info("Aucune donnée exploitable dans bilan_lives.json pour le moment.")
        return

    rows = []
    for sig, item in raw.items():
        if not isinstance(item, dict):
            continue
        statut = str(item.get("statut", "")).upper().strip()
        is_win = 1 if statut in ("GAGNE", "GAGNÉ", "WIN", "WON") else (0 if statut in ("PERDU", "LOSS", "LOST") else None)
        cote = float(item.get("cote_alerte") or 0.0)
        profit = (cote - 1.0) if is_win == 1 and cote > 0 else (-1.0 if is_win == 0 else 0.0)
        rows.append({
            "sig": sig,
            "date": item.get("date", ""),
            "competition": item.get("competition", "Inconnue"),
            "match": item.get("match", ""),
            "joueur": item.get("joueur", ""),
            "tier": item.get("tier_initial") or item.get("radar_tier") or "N/A",
            "marche": item.get("marche_initial", "N/A"),
            "score_live": float(item.get("score_live_initial") or 0.0),
            "score_pm": float(item.get("score_pm") or 0.0),
            "cote": cote,
            "minute_alerte": int(item.get("minute_alerte") or 0),
            "score_alerte": item.get("score_match_alerte", ""),
            "statut": statut,
            "is_win": is_win,
            "profit_u": profit,
            "delai_min": float(item.get("delai_min") or 0.0),
            "remplace": bool(item.get("remplace", False)),
            "preuves": item.get("preuves_initiales") or [],
        })

    df = pd.DataFrame(rows)
    df_clos = df[df["is_win"].notna()].copy()
    if df_clos.empty:
        st.info("Aucun signal clôturé (GAGNE / PERDU) à auditer pour l'instant.")
        return

    n = len(df_clos)
    wins = int(df_clos["is_win"].sum())
    winrate = (wins / n) * 100
    profit_net = float(df_clos["profit_u"].sum())
    roi = (profit_net / n) * 100
    cote_moy = float(df_clos["cote"].mean())
    df_clos["cumul_u"] = df_clos["profit_u"].cumsum()
    pic = df_clos["cumul_u"].cummax()
    drawdown = float((df_clos["cumul_u"] - pic).min())

    col_prof = "#34d399" if profit_net >= 0 else "#f87171"
    col_roi = "#34d399" if roi >= 0 else "#f87171"
    def _kpi_card(titre, valeur, sous_texte="", couleur_val="#f8fafc"):
        sub_html = f"<div style='font-size:0.82rem;color:#cbd5e1;margin-top:4px;'>{sous_texte}</div>" if sous_texte else ""
        return (
            "<div style='background:#0f172a;border:1px solid #334155;border-radius:10px;padding:14px 12px;text-align:center;'>"
            f"<div style='font-size:0.85rem;color:#cbd5e1;font-weight:600;margin-bottom:6px;'>{titre}</div>"
            f"<div style='font-size:1.55rem;color:{couleur_val};font-weight:800;line-height:1.1;'>{valeur}</div>"
            f"{sub_html}</div>"
        )
    c1, c2, c3, c4, c5 = st.columns(5)
    c1.markdown(_kpi_card("Signaux clôturés", f"{n}"), unsafe_allow_html=True)
    c2.markdown(_kpi_card("Taux de réussite", f"{winrate:.1f}%", f"{wins}/{n}", "#38bdf8"), unsafe_allow_html=True)
    c3.markdown(_kpi_card("Profit net (1u/bet)", f"{profit_net:+.2f} u", "", col_prof), unsafe_allow_html=True)
    c4.markdown(_kpi_card("ROI / Yield", f"{roi:+.1f}%", "", col_roi), unsafe_allow_html=True)
    c5.markdown(_kpi_card("Max Drawdown", f"{drawdown:.2f} u", f"Cote moy. {cote_moy:.2f}", "#f87171"), unsafe_allow_html=True)

    with st.expander("📋 Bilan complet d'audit en 6 points (lecture seule)", expanded=True):
        # 1. Architecture
        st.markdown("### 1. Architecture prédictive & séparation des rôles")
        st.markdown(
            "- **`poll_pont_live.py`** (cron `*/2` avec verrou `flock`) : collecte des flux live.\n"
            "- **`scanner_live.py`** : règles de déclenchement et formatage des alertes.\n"
            "- **`app_buteur.py`** : interface Streamlit principale (`http://158.69.62.36:8501/`).\n"
            "- **`audit_moteur.py`** : module d'audit local en lecture seule (aucun appel API)."
        )

        # 2. Fiabilité des données LIVE
        st.markdown("### 2. Fiabilité des données LIVE")
        sans_cote = int((df_clos["cote"] <= 0).sum())
        sans_score = int((df_clos["score_live"] <= 0).sum())
        st.markdown(
            f"- **Signaux clôturés dans `bilan_lives.json`** : **{n}**\n"
            f"- **Données manquantes** : `{sans_cote}` sans cote, `{sans_score}` sans `score_live_initial`."
        )

        # 3. Conditions de déclenchement
        st.markdown("### 3. Conditions de déclenchement")
        nb_t3 = int((df_clos["tier"] == "+++").sum())
        nb_t2 = int((df_clos["tier"] == "++").sum())
        st.markdown(
            "- **Filtre de cote minimum** : aucun filtre dur `cote > 2.0` (la cote sert à l'affichage).\n"
            f"- **Répartition des tiers** : **{nb_t3}** alertes `+++` / **{nb_t2}** alertes `++`."
        )

        # 4. Cohérence & intégrité des clés
        st.markdown("### 4. Apprentissage, cohérence & intégrité des clés")
        histo_path = Path("/home/ubuntu/radar/alertes_radar_histo.json")
        if histo_path.exists():
            try:
                histo = json.load(open(histo_path, encoding="utf-8"))
                manquants = [k for k in histo.keys() if k not in raw]
                st.markdown(
                    f"- **Écart `alertes_radar_histo.json` vs `bilan_lives.json`** : **{len(manquants)}** clé(s) au format différent (`Match|Joueur|Tier` au lieu de `DATE|Match|Joueur`)."
                )
            except Exception:
                st.markdown("- Impossible de lire `alertes_radar_histo.json`.")
        else:
            st.markdown("- `alertes_radar_histo.json` introuvable.")

        # 5. Performances statistiques démontrées
        st.markdown("### 5. Performances statistiques réellement démontrées")
        nb_remp = int(df_clos["remplace"].sum())
        pct_remp = (nb_remp / n * 100) if n else 0
        st.markdown(
            f"- **Bilan brut** : **{wins} GAGNÉ / {n - wins} PERDU** (**{winrate:.1f} %**)\n"
            f"- **Profit net (1u/alerte)** : **{profit_net:+.2f} u** | **ROI** : **{roi:+.1f} %** | **Max Drawdown** : **{drawdown:.2f} u**\n"
            f"- **Remplacements** : **{nb_remp}/{n}** joueurs sortis avant la fin ({pct_remp:.1f} %)."
        )

        # 6. Marges de progression
        st.markdown("### 6. Marges de progression (priorités)")
        st.markdown(
            "1. **Normaliser la clé de rapprochement** (`sig` unique) entre `alertes_radar_histo.json` et `bilan_lives.json`.\n"
            "2. **Surveiller l'impact des remplacements** dans l'onglet *Tiers & Scores* (`Remplacé` vs `Match complet`).\n"
            "3. **Ne toucher à aucun seuil tant que `n < 100`** afin d'accumuler un échantillon statistiquement représentatif."
        )

    t1, t2, t3, t4, t5 = st.tabs([
        "Courbe & Calibration",
        "Tiers & Scores",
        "Preuves gagnantes",
        "Ligues & Minutes",
        "Journal détaillé",
    ])

    with t1:
        st.line_chart(df_clos["cumul_u"].reset_index(drop=True), height=260)
        st.caption("Profit cumulé en unités (mise fixe de 1u par alerte clôturée).")
        df_clos["tranche_cote"] = pd.cut(
            df_clos["cote"], bins=[0, 1.8, 2.2, 3.0, 100],
            labels=["< 1.80", "1.80 - 2.20", "2.20 - 3.00", "> 3.00"]
        )
        cal = df_clos.groupby("tranche_cote", observed=False).agg(
            n=("is_win", "count"),
            winrate=("is_win", lambda s: round(s.mean() * 100, 1) if len(s) else 0),
            profit_u=("profit_u", lambda s: round(s.sum(), 2)),
            roi=("profit_u", lambda s: round((s.sum() / len(s)) * 100, 1) if len(s) else 0),
        )
        st.dataframe(cal, use_container_width=True)

    with t2:
        g_tier = df_clos.groupby("tier").agg(
            n=("is_win", "count"),
            winrate=("is_win", lambda s: round(s.mean() * 100, 1)),
            cote_moy=("cote", lambda s: round(s.mean(), 2)),
            score_live_moy=("score_live", lambda s: round(s.mean(), 1)),
            profit_u=("profit_u", lambda s: round(s.sum(), 2)),
            roi=("profit_u", lambda s: round((s.sum() / len(s)) * 100, 1)),
        ).sort_values("profit_u", ascending=False)
        st.markdown("**Performance par Tier (`radar_tier` / `tier_initial`)**")
        st.dataframe(g_tier, use_container_width=True)

        df_clos["tranche_score"] = pd.cut(
            df_clos["score_live"], bins=[-1, 70, 85, 95, 200],
            labels=["<= 70", "70 - 85", "85 - 95", "> 95"]
        )
        g_sc = df_clos.groupby("tranche_score", observed=False).agg(
            n=("is_win", "count"),
            winrate=("is_win", lambda s: round(s.mean() * 100, 1) if len(s) else 0),
            profit_u=("profit_u", lambda s: round(s.sum(), 2)),
        )
        st.markdown("**Calibration par `score_live_initial`**")
        st.dataframe(g_sc, use_container_width=True)

        df_clos["statut_remplace"] = df_clos["remplace"].map({True: "Remplacé (sorti)", False: "Match complet"})
        g_remp = df_clos.groupby("statut_remplace").agg(
            n=("is_win", "count"),
            winrate=("is_win", lambda s: round(s.mean() * 100, 1)),
            cote_moy=("cote", lambda s: round(s.mean(), 2)),
            profit_u=("profit_u", lambda s: round(s.sum(), 2)),
            roi=("profit_u", lambda s: round((s.sum() / len(s)) * 100, 1)),
        ).sort_values("profit_u", ascending=False)
        st.markdown("**Impact des remplacements (`remplace`)**")
        st.dataframe(g_remp, use_container_width=True)

    with t3:
        p_rows = []
        for _, r in df_clos.iterrows():
            for pr in r["preuves"]:
                p_rows.append({"preuve": pr, "is_win": r["is_win"], "profit_u": r["profit_u"]})
        if p_rows:
            df_p = pd.DataFrame(p_rows).groupby("preuve").agg(
                apparitions=("is_win", "count"),
                winrate=("is_win", lambda s: round(s.mean() * 100, 1)),
                profit_u=("profit_u", lambda s: round(s.sum(), 2)),
            ).sort_values("profit_u", ascending=False)
            st.markdown("**Impact de chaque preuve (`preuves_initiales`)**")
            st.dataframe(df_p, use_container_width=True)
        else:
            st.info("Aucune preuve enregistrée.")

    with t4:
        col_a, col_b = st.columns(2)
        with col_a:
            st.markdown("**Par compétition**")
            g_comp = df_clos.groupby("competition").agg(
                n=("is_win", "count"),
                winrate=("is_win", lambda s: round(s.mean() * 100, 1)),
                profit_u=("profit_u", lambda s: round(s.sum(), 2)),
            ).sort_values("profit_u", ascending=False)
            st.dataframe(g_comp, use_container_width=True)
        with col_b:
            st.markdown("**Par minute d'alerte**")
            df_clos["tranche_min"] = pd.cut(
                df_clos["minute_alerte"], bins=[-1, 30, 55, 75, 130],
                labels=["0-30'", "31-55'", "56-75'", "76'+"]
            )
            g_min = df_clos.groupby("tranche_min", observed=False).agg(
                n=("is_win", "count"),
                winrate=("is_win", lambda s: round(s.mean() * 100, 1) if len(s) else 0),
                profit_u=("profit_u", lambda s: round(s.sum(), 2)),
            )
            st.dataframe(g_min, use_container_width=True)

    with t5:
        filtre = st.selectbox("Filtrer", ["Tous", "GAGNE", "PERDU"])
        sub = df_clos if filtre == "Tous" else df_clos[df_clos["statut"] == filtre]
        cols = ["date", "competition", "match", "joueur", "tier", "cote", "score_live", "minute_alerte", "statut", "profit_u", "remplace"]
        st.dataframe(sub[cols], use_container_width=True)
