"""Interface Streamlit de l'agent MaintiDoc (semaine 4) : réponse sourcée, historique MCP et ticket
approuvé par l'utilisateur.

Lancement : streamlit run app/agent_app.py
Scénario de démonstration : « La pompe POMPE-A-01 affiche encore P-12. Prépare un ticket. »
"""
from __future__ import annotations

import sys
from pathlib import Path

import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src import config  # noqa: E402
from src.acces.controle import charger_utilisateurs  # noqa: E402
from src.agent.graphe import construire_graphe, demarrer, reprendre  # noqa: E402
from src.generation.vlm import ClientVLM  # noqa: E402

st.set_page_config(page_title="MaintiDoc – agent", page_icon="🛠️", layout="wide")

STATUTS = {"answered": ("success", "✅ Réponse sourcée"), "needs_clarification": ("warning", "❓ Précision nécessaire"),
           "insufficient_sources": ("info", "📭 Sources insuffisantes"), "refused": ("error", "⛔ Demande refusée")}


@st.cache_resource(show_spinner="Chargement des modèles de recherche…")
def agent():
    from src.indexation.embeddings import encodeur_image, encodeur_texte
    _ = (encodeur_texte(), encodeur_image())
    return construire_graphe(vlm=ClientVLM())          # checkpointer en mémoire, partagé par la session


utilisateurs = charger_utilisateurs()
with st.sidebar:
    st.header("Utilisateur (fictif)")
    utilisateur = st.selectbox("Connecté en tant que", list(utilisateurs),
                               format_func=lambda u: f"{u} – {utilisateurs[u]['nom']}")
    st.caption("Groupes : " + ", ".join(utilisateurs[utilisateur]["groupes"]))
    st.divider()
    st.caption(f"Modèle : `{config.VLM_MODELE}`  \nBudgets : 6 appels modèle, 3 appels MCP, "
               f"{config.BUDGET_SECONDES:.0f} s hors attente humaine")
    if st.button("Nouvelle demande"):
        st.session_state.pop("demande", None)

if st.session_state.get("demande", {}).get("utilisateur") not in (None, utilisateur):
    st.session_state.pop("demande", None)          # changement d'utilisateur : on repart de zéro

st.title("🛠️ MaintiDoc – assistant et tickets")
col_q, col_p = st.columns([3, 1])
with col_q:
    question = st.text_area("Question", height=90,
                            placeholder="La pompe POMPE-A-01 affiche encore P-12. Prépare un ticket.")
with col_p:
    fichier = st.file_uploader("Photo (facultatif)", type=["jpg", "jpeg", "png"])

if st.button("Envoyer", type="primary") and question.strip():
    with st.spinner("Accès, historique MCP, recherche des sources et rédaction…"):
        r = demarrer(agent(), question, utilisateur, photo=fichier.getvalue() if fichier else None)
    st.session_state["demande"] = {"utilisateur": utilisateur, **r}

r = st.session_state.get("demande")
if r:
    res = r.get("resultat") or {}
    rep = res.get("reponse")
    if rep:
        genre, titre = STATUTS[rep["status"]]
        getattr(st, genre)(f"**{titre}**\n\n{rep['answer']}")
        if rep.get("clarification_question"):
            st.warning(f"**Question :** {rep['clarification_question']}")
        if rep.get("uncertainties"):
            st.markdown("**Incertitudes**\n" + "\n".join(f"- {u}" for u in rep["uncertainties"]))
        if rep["citations"]:
            st.markdown("**Citations** : " + " · ".join(
                f"`{c['document_id']}`" + (f" p.{c['page']}" if c["page"] else "") for c in rep["citations"]))
    for m in r.get("messages", []):
        st.info(m)

    if r.get("historique"):
        with st.expander(f"Historique MCP – {r['historique']['equipment_id']}"):
            st.dataframe(r["historique"]["interventions"], use_container_width=True)
            ouverts = r.get("tickets_ouverts") or []
            st.caption("Tickets ouverts : " + (", ".join(t["ticket"] for t in ouverts) or "aucun"))

    if r["etape"] == "attente_approbation" and r.get("brouillon"):
        b = r["brouillon"]
        st.subheader("Brouillon de ticket – validation humaine")
        if b.get("doublon_probable"):
            st.warning("Un ticket est déjà ouvert pour cet équipement : vérifiez qu'il ne s'agit pas d'un doublon.")
        st.caption(f"Équipement : **{b['equipment_id']}** · priorité proposée : {b['priorite']}")
        titre = st.text_input("Titre", value=b["title"], max_chars=120, key=f"t_{r['thread_id']}_{b['title']}")
        description = st.text_area("Description", value=b["description"], height=160,
                                   key=f"d_{r['thread_id']}_{hash(b['description'])}")
        modifie = (titre, description) != (b["title"], b["description"])
        if modifie:
            st.info("Contenu modifié : il sera présenté à nouveau pour une validation de ce texte exact.")
        c1, c2 = st.columns(2)
        if c1.button("Valider ce contenu" if modifie else "✅ Approuver et créer le ticket", type="primary"):
            with st.spinner("Création via le serveur MCP…"):
                r2 = reprendre(agent(), r["thread_id"], utilisateur,
                               {"decision": "approuver", "title": titre, "description": description})
            st.session_state["demande"] = {"utilisateur": utilisateur, **r2}
            st.rerun()
        if c2.button("❌ Refuser"):
            r2 = reprendre(agent(), r["thread_id"], utilisateur, {"decision": "refuser"})
            st.session_state["demande"] = {"utilisateur": utilisateur, **r2}
            st.rerun()

    if r.get("ticket"):
        t = r["ticket"]
        if t.get("doublon"):
            st.warning(f"Ce ticket existait déjà : **{t['ticket']}** (aucun doublon créé).")
        else:
            st.success(f"Ticket créé : **{t['ticket']}** (statut {t['statut']}).")

    with st.expander("Traçabilité"):
        st.json({"etape": r["etape"], "equipement": r.get("equipement"), "appels_mcp": r.get("appels_mcp"),
                 "trace": res.get("trace")})
