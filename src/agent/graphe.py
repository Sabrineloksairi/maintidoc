"""Workflow agentique MaintiDoc (semaine 4) avec LangGraph — cahier des charges, section 6 :

  Vérifier les accès → Analyser la demande → Consulter l'historique via MCP si nécessaire
  → Rechercher les sources et construire la réponse vérifiée (chaîne de la semaine 3)
  → Répondre ou demander une clarification → Préparer un ticket si demandé (ticket_draft_v1)
  → ATTENDRE L'APPROBATION HUMAINE (interrupt) → Créer le ticket via MCP.

- LangGraph gère l'état, les transitions, la limite de boucle (3 tours d'édition au plus) et
  l'interruption pour validation humaine (checkpointer : la demande reprend où elle s'était arrêtée).
- LangChain (langchain_core) compose la chaîne de rédaction du brouillon : prompt → VLM → validation.
- Le jeton d'approbation n'est émis que dans le nœud qui suit la reprise humaine, pour le contenu
  exact approuvé ; le serveur MCP le revérifie (utilisateur + contenu + expiration + doublon).
- Budgets : 3 appels MCP et 6 appels au modèle par demande (attente humaine non comptée).
"""
from __future__ import annotations

import io
import json
import re
import uuid
from typing import Any, TypedDict

from langchain_core.runnables import RunnableLambda
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from PIL import Image
from pydantic import ValidationError

from src import config
from src.acces.controle import groupes_de
from src.generation.assistant import repondre
from src.generation.contexte import source_historique_mcp
from src.generation.gardes import equipements_question
from src.generation.prompts import charger
from src.generation.schema import BrouillonTicket, extraire_json
from src.generation.vlm import ErreurVLM, client_par_defaut
from src.mcp_maintenance.client import ClientMaintenance, ErreurMCP
from src.mcp_maintenance.securite import emettre_approbation

VEUT_TICKET = re.compile(r"\b(pr[ée]par\w*|cr[ée]+\w*|ouvr\w*|r[ée]dig\w*|fai[st]?|d[ée]clar\w*)\b.{0,30}\bticket", re.I)
VEUT_HISTORIQUE = re.compile(r"historique|intervention|d[ée]j[àa]|pr[ée]c[ée]dent|derni[eè]re? fois|ticket[s]? ouvert|r[ée]current", re.I)
MAX_TOURS_EDITION = 3


class Etat(TypedDict, total=False):
    utilisateur: str
    question: str
    photo: bytes | None
    mode: str
    groupes: list[str]
    equipement: str | None
    candidats: list[str]
    veut_ticket: bool
    veut_historique: bool
    historique: dict | None
    tickets_ouverts: dict | None
    resultat: dict                    # sortie complète de la chaîne de réponse (semaine 3)
    brouillon: dict | None
    tours_edition: int
    ticket: dict | None
    etape: str
    messages: list[str]
    appels_mcp: list[dict]


def _image(etat: Etat) -> Image.Image | None:
    return Image.open(io.BytesIO(etat["photo"])) if etat.get("photo") else None


def construire_graphe(vlm=None, checkpointer=None):
    """vlm : client du modèle (VLMFactice dans les tests) ; checkpointer : InMemorySaver par défaut."""

    def modele():
        return vlm or client_par_defaut()

    # --- nœuds ------------------------------------------------------------------------------
    def acces(etat: Etat) -> dict:
        return {"groupes": groupes_de(etat["utilisateur"]), "messages": [], "appels_mcp": [],
                "tours_edition": 0, "ticket": None, "brouillon": None}

    def analyser(etat: Etat) -> dict:
        reperes = sorted(equipements_question(etat["question"]))
        return {"equipement": reperes[0] if len(reperes) == 1 else None, "candidats": reperes,
                "veut_ticket": bool(VEUT_TICKET.search(etat["question"])),
                "veut_historique": bool(VEUT_HISTORIQUE.search(etat["question"]))}

    def historique(etat: Etat) -> dict:
        client = ClientMaintenance(etat["utilisateur"], appels=list(etat.get("appels_mcp", [])))
        eq = etat["equipement"]
        try:
            hist, ouverts = client.appeler(("get_equipment_history", {"equipment_id": eq}),
                                           ("get_open_tickets", {"equipment_id": eq}))
            return {"historique": hist, "tickets_ouverts": ouverts, "appels_mcp": client.appels}
        except ErreurMCP as e:
            return {"historique": None, "tickets_ouverts": None, "appels_mcp": client.appels,
                    "messages": etat["messages"] + [f"Historique indisponible : {e}"]}

    def reponse(etat: Etat) -> dict:
        externes = []
        if etat.get("historique"):
            externes.append(source_historique_mcp(etat["historique"], etat.get("tickets_ouverts"),
                                                  etat["groupes"], numero=0))
        r = repondre(etat["question"], etat["utilisateur"], photo=_image(etat), mode=etat.get("mode", "texte_images"),
                     vlm=modele(), sources_externes=externes)
        return {"resultat": r}

    def preparer_ticket(etat: Etat) -> dict:
        p = charger("ticket_draft")
        rep = etat["resultat"]["reponse"]
        restants = config.MAX_APPELS_MODELE - etat["resultat"]["trace"].get("appels_modele", 0)
        if restants < 1:
            return {"etape": "termine", "messages": etat["messages"] + ["Budget d'appels au modèle épuisé : "
                                                                         "pas de brouillon de ticket."]}
        variables = {
            "equipement": etat["equipement"], "question": etat["question"],
            "reponse": rep["answer"] + "\nRéférences : " + "; ".join(
                f"{c['document_id']} p.{c['page']}" for c in rep["citations"]),
            "historique": json.dumps((etat.get("historique") or {}).get("interventions", [])[-6:], ensure_ascii=False),
            "tickets_ouverts": json.dumps((etat.get("tickets_ouverts") or {}).get("tickets_ouverts", []),
                                          ensure_ascii=False)}
        # Chaîne LangChain : gabarit versionné → VLM → JSON validé par Pydantic
        chaine = (RunnableLambda(lambda v: p.remplir(**v))
                  | RunnableLambda(lambda texte: modele().generer(p.system, texte, timeout=config.BUDGET_SECONDES).texte)
                  | RunnableLambda(extraire_json)
                  | RunnableLambda(lambda d: BrouillonTicket(**{**d, "equipment_id": etat["equipement"]})))
        try:
            brouillon = chaine.invoke(variables)
        except (ErreurVLM, ValueError, ValidationError, TypeError) as e:
            return {"etape": "termine", "messages": etat["messages"] + [f"Brouillon de ticket impossible : {e}"]}
        if (etat.get("tickets_ouverts") or {}).get("tickets_ouverts"):
            brouillon.doublon_probable = True                 # contrôle déterministe, en plus du modèle
        return {"brouillon": brouillon.model_dump(), "etape": "attente_approbation"}

    def approbation(etat: Etat):
        decision = interrupt({"brouillon": etat["brouillon"],
                              "tickets_ouverts": (etat.get("tickets_ouverts") or {}).get("tickets_ouverts", [])})
        if decision.get("decision") != "approuver":
            return Command(goto=END, update={"etape": "refuse",
                                             "messages": etat["messages"] + ["Ticket non créé : refusé par l'utilisateur."]})
        b = etat["brouillon"]
        titre, description = decision.get("title", b["title"]), decision.get("description", b["description"])
        if (titre, description) != (b["title"], b["description"]):
            # Contenu modifié : il doit être revu et approuvé tel quel (nouvelle validation).
            tours = etat.get("tours_edition", 0) + 1
            if tours >= MAX_TOURS_EDITION:
                return Command(goto=END, update={"etape": "abandonne", "messages": etat["messages"] + [
                    "Trop de modifications successives : demande abandonnée."]})
            try:
                nouveau = BrouillonTicket(**{**b, "title": titre, "description": description}).model_dump()
            except ValidationError as e:
                return Command(goto="approbation", update={"tours_edition": tours, "messages": etat["messages"] + [
                    f"Modification invalide : {e.errors()[0]['msg']}"]})
            return Command(goto="approbation", update={"brouillon": nouveau, "tours_edition": tours})
        return Command(goto="creer_ticket", update={"etape": "approuve"})

    def creer_ticket(etat: Etat) -> dict:
        b = etat["brouillon"]
        jeton = emettre_approbation(etat["utilisateur"], b["equipment_id"], b["title"], b["description"])
        client = ClientMaintenance(etat["utilisateur"], appels=list(etat.get("appels_mcp", [])))
        try:
            (ticket,) = client.appeler(("create_ticket", {"equipment_id": b["equipment_id"], "title": b["title"],
                                                          "description": b["description"], "approval_token": jeton}))
        except ErreurMCP as e:
            return {"etape": "echec_creation", "appels_mcp": client.appels,
                    "messages": etat["messages"] + [f"Création refusée par le service : {e}"]}
        return {"ticket": ticket, "etape": "ticket_cree", "appels_mcp": client.appels}

    def fin_sans_ticket(etat: Etat) -> dict:
        messages = list(etat["messages"])
        if etat.get("veut_ticket"):
            if not etat.get("equipement"):
                messages.append("Pour préparer un ticket, précisez le repère de l'équipement "
                                + (f"({' ou '.join(etat['candidats'])})." if etat.get("candidats") else "(ex. POMPE-A-01)."))
            elif etat.get("historique") is None:
                messages.append(f"Pas de ticket : l'équipement {etat['equipement']} n'est pas accessible pour votre profil.")
            else:
                messages.append("Pas de ticket : la réponse n'est pas assez établie (sources insuffisantes, "
                                "clarification ou refus).")
        return {"etape": "termine", "messages": messages}

    # --- transitions ----------------------------------------------------------------------------
    def apres_analyse(etat: Etat) -> str:
        return "historique" if etat.get("equipement") and (etat["veut_historique"] or etat["veut_ticket"]) else "reponse"

    def apres_reponse(etat: Etat) -> str:
        ok = etat["resultat"]["reponse"]["status"] == "answered"
        if etat.get("veut_ticket") and etat.get("equipement") and etat.get("historique") is not None and ok:
            return "preparer_ticket"
        return "fin_sans_ticket"

    g = StateGraph(Etat)
    for nom, fn in [("acces", acces), ("analyser", analyser), ("historique", historique), ("reponse", reponse),
                    ("preparer_ticket", preparer_ticket), ("approbation", approbation),
                    ("creer_ticket", creer_ticket), ("fin_sans_ticket", fin_sans_ticket)]:
        g.add_node(nom, fn)
    g.add_edge(START, "acces")
    g.add_edge("acces", "analyser")
    g.add_conditional_edges("analyser", apres_analyse, ["historique", "reponse"])
    g.add_edge("historique", "reponse")
    g.add_conditional_edges("reponse", apres_reponse, ["preparer_ticket", "fin_sans_ticket"])
    g.add_conditional_edges("preparer_ticket", lambda e: "approbation" if e.get("brouillon") else END,
                            ["approbation", END])
    g.add_edge("creer_ticket", END)
    g.add_edge("fin_sans_ticket", END)
    return g.compile(checkpointer=checkpointer or InMemorySaver())


# --- Interface utilisée par l'API et Streamlit ------------------------------------------------------
class ProprietaireInvalide(PermissionError):
    pass


def _resume(graphe, cfg: dict) -> dict[str, Any]:
    st = graphe.get_state(cfg)
    v = st.values
    attente = [i.value for t in st.tasks for i in (t.interrupts or [])]
    return {"thread_id": cfg["configurable"]["thread_id"],
            "etape": "attente_approbation" if attente else v.get("etape", "termine"),
            "resultat": v.get("resultat"), "historique": v.get("historique"),
            "tickets_ouverts": (v.get("tickets_ouverts") or {}).get("tickets_ouverts"),
            "brouillon": attente[0]["brouillon"] if attente else v.get("brouillon"),
            "ticket": v.get("ticket"), "messages": v.get("messages", []),
            "appels_mcp": v.get("appels_mcp", []), "equipement": v.get("equipement")}


def demarrer(graphe, question: str, utilisateur: str, photo: bytes | None = None, mode: str = "texte_images") -> dict:
    cfg = {"configurable": {"thread_id": str(uuid.uuid4())}, "recursion_limit": 25}
    graphe.invoke({"question": question, "utilisateur": utilisateur, "photo": photo, "mode": mode}, cfg)
    return _resume(graphe, cfg)


def reprendre(graphe, thread_id: str, utilisateur: str, decision: dict) -> dict:
    """decision = {"decision": "approuver" | "refuser", "title": …, "description": …}"""
    cfg = {"configurable": {"thread_id": thread_id}, "recursion_limit": 25}
    st = graphe.get_state(cfg)
    if not st.values or st.values.get("utilisateur") != utilisateur:
        raise ProprietaireInvalide("cette demande n'appartient pas à cet utilisateur")
    if not st.tasks or not any(t.interrupts for t in st.tasks):
        return _resume(graphe, cfg)                          # rien en attente : pas de nouvelle action
    graphe.invoke(Command(resume=decision), cfg)
    return _resume(graphe, cfg)
