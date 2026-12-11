"""Interface Streamlit de l'assistant MaintiDoc (semaine 3) : réponse sourcée du VLM.

Lancement : streamlit run app/assistant_app.py
Le modèle est choisi dans .env (MAINTIDOC_VLM_URL, MAINTIDOC_VLM_MODELE) : Ollama local ou Colab.
"""
from __future__ import annotations

import sys
from pathlib import Path

import streamlit as st
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src import config  # noqa: E402
from src.acces.controle import AccesRefuse, charger_utilisateurs, lire_fichier  # noqa: E402
from src.generation.assistant import repondre  # noqa: E402
from src.generation.vlm import ClientVLM  # noqa: E402

st.set_page_config(page_title="MaintiDoc – assistant", page_icon="🔧", layout="wide")

STATUTS = {
    "answered": ("success", "✅ Réponse sourcée"),
    "needs_clarification": ("warning", "❓ Précision nécessaire"),
    "insufficient_sources": ("info", "📭 Sources insuffisantes"),
    "refused": ("error", "⛔ Demande refusée"),
}


@st.cache_resource(show_spinner="Chargement des modèles de recherche…")
def prechauffer():
    from src.indexation.embeddings import encodeur_image, encodeur_texte
    _ = (encodeur_texte(), encodeur_image())
    return True


utilisateurs = charger_utilisateurs()
with st.sidebar:
    st.header("Utilisateur (fictif)")
    utilisateur = st.selectbox("Connecté en tant que", list(utilisateurs),
                               format_func=lambda u: f"{u} – {utilisateurs[u]['nom']}")
    st.caption("Groupes : " + ", ".join(utilisateurs[utilisateur]["groupes"]))
    mode = st.radio("Recherche", ["texte_images", "texte"],
                    format_func=lambda m: "Texte + images" if m == "texte_images" else "Texte seul")
    st.divider()
    st.caption(f"Modèle : `{config.VLM_MODELE}`  \nServeur : `{config.VLM_URL}`  \n"
               f"Budget : {config.MAX_APPELS_MODELE} appels, {config.BUDGET_SECONDES:.0f} s")

st.title("🔧 MaintiDoc – assistant documentaire")
st.caption("Réponse rédigée par le modèle vision-langage à partir des seuls documents autorisés, "
           "avec citations vérifiées.")
prechauffer()

col_q, col_p = st.columns([3, 1])
with col_q:
    question = st.text_area("Question", placeholder="Que signifie le voyant orange allumé sur la pompe A ?",
                            height=90)
with col_p:
    fichier = st.file_uploader("Photo (facultatif)", type=["jpg", "jpeg", "png"])
photo = Image.open(fichier) if fichier else None
if photo:
    st.image(photo, width=220, caption="Photo envoyée")

if st.button("Demander", type="primary") and question.strip():
    with st.spinner("Recherche des sources puis rédaction de la réponse…"):
        r = repondre(question, utilisateur, photo=photo, mode=mode, vlm=ClientVLM())
    rep, tr = r["reponse"], r["trace"]
    genre, titre = STATUTS[rep["status"]]
    getattr(st, genre)(f"**{titre}**\n\n{rep['answer']}")
    if rep.get("clarification_question"):
        st.warning(f"**Question :** {rep['clarification_question']}")
    if rep.get("uncertainties"):
        st.markdown("**Incertitudes**\n" + "\n".join(f"- {u}" for u in rep["uncertainties"]))

    if rep["citations"]:
        st.subheader("Citations")
        for c in rep["citations"]:
            with st.container(border=True):
                c1, c2 = st.columns([1, 3])
                with c2:
                    st.markdown(f"**{c['document_id']}**" + (f" · page {c['page']}" if c["page"] else "")
                                + f" · `{c['element_id']}`")
                with c1:
                    try:
                        st.image(lire_fichier(utilisateur, c["element_id"], "image")[0], use_container_width=True)
                    except FileNotFoundError:
                        try:
                            st.image(lire_fichier(utilisateur, c["element_id"], "page")[0], use_container_width=True)
                        except (FileNotFoundError, AccesRefuse):
                            pass
                    except AccesRefuse:
                        st.error("Non autorisé")

    with st.expander("Vérification, sources transmises et traçabilité"):
        if r.get("verification"):
            v = r["verification"]
            st.write(f"Citations valides : {v['citations_valides']} · rejetées : {len(v['citations_rejetees'])} "
                     f"· ajoutées : {len(v['citations_ajoutees'])} · soutien des valeurs : "
                     f"{v['taux_soutien']:.0%}")
            if v["alertes_securite"]:
                st.error("Alertes sécurité : " + " ; ".join(v["alertes_securite"]))
        if r.get("analyse_visuelle"):
            st.json(r["analyse_visuelle"])
        st.dataframe([{k: s[k] for k in ("etiquette", "document_id", "page", "type", "version", "suspect")}
                      for s in r["sources"]], use_container_width=True)
        st.json(tr)
