def _charger_cles_alertes_existantes(histo_path: str) -> set:
    cles = set()
    data = mb.charger_json_local(histo_path)
    items = data if isinstance(data, list) else (data.get("alertes") if isinstance(data, dict) else [])
    for it in (items or []):
        if isinstance(it, dict):
            m_nom = str(it.get("match") or "")
            j_nom = str(it.get("joueur") or "")
            cons = str(it.get("conseil") or it.get("niveau") or "")
            if m_nom or j_nom or cons:
                cles.add(f"{m_nom}|{j_nom}|{cons}")
    return cles


def _notifier_nouvelles_alertes(tous_live: dict, alertes_deja_vues: set, ntfy_topic: str):
    if not ntfy_topic:
        return
    for _, lv in (tous_live or {}).items():
        if lv.get("termine"):
            continue
        match_nom = lv.get("match", "")
        min_l = lv.get("minute", 0)
        score_str = f"{lv.get('score_dom', 0)}-{lv.get('score_ext', 0)}"
        for j in lv.get("classement_live", []):
            if j.get("Remplacé"):
                continue
            cons = str(j.get("Conseil Live") or "")
            if cons.startswith("[+++]") or cons.startswith("[++]"):
                cle_alerte = f"{match_nom}|{j.get('Joueur')}|{cons}"
                if cle_alerte not in alertes_deja_vues:
                    alertes_deja_vues.add(cle_alerte)
                    _envoyer_ntfy_rapide(
                        topic=ntfy_topic,
                        titre=f"LIVE BUTEUR ({min_l}') • {match_nom}",
                        message=f"{j.get('Joueur')} ({score_str}) -> {cons} | Score {j.get('Score Live')}",
                    )


if __name__ == "__main__":
    vues = _charger_cles_alertes_existantes(FICHIER_HISTO)
    debut_run = time.time()
    for i in range(25):
        actif = executer_cycle_autonome(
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
