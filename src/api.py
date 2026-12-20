"""API FastAPI de MaintiDoc : recherche (L2), réponse sourcée (semaine 3), agent avec tickets (semaine 4).

Lancement : uvicorn src.api:app --reload
Identification simplifiée du prototype : en-tête HTTP « X-Utilisateur » (identifiant de
config/utilisateurs.yaml) ; en production, il serait fourni par l'authentification de l'entreprise (SSO).
Chaque refus (utilisateur inconnu, accès interdit, quota) est journalisé sans contenu brut.
"""
from __future__ import annotations

import io

from fastapi import FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.responses import Response
from PIL import Image

from pydantic import BaseModel

from src.agent.graphe import ProprietaireInvalide, construire_graphe, demarrer, reprendre
from src.acces.controle import AccesRefuse, UtilisateurInconnu, groupes_de, lire_fichier
from src.generation.assistant import repondre
from src.generation.vlm import client_par_defaut
from src.recherche.moteur import MODES, rechercher
from src.surveillance import journaliser, quota

app = FastAPI(title="MaintiDoc – assistant documentaire multimodal", version="0.4")
_graphe = None


def graphe():
    """Workflow LangGraph partagé (checkpointer en mémoire : les demandes en attente d'approbation
    sont perdues au redémarrage de l'API, ce qui est acceptable pour le prototype)."""
    global _graphe
    if _graphe is None:
        _graphe = construire_graphe(vlm=client_par_defaut())
    return _graphe


def _verifier(utilisateur: str | None, cout: bool = False, route: str | None = None) -> str:
    """Identifie l'utilisateur ; cout=True : demande coûteuse, soumise au quota horaire."""
    if not utilisateur:
        journaliser("utilisateur_absent", None, route=route)
        raise HTTPException(401, "En-tête X-Utilisateur manquant")
    try:
        groupes_de(utilisateur)
    except UtilisateurInconnu:
        journaliser("utilisateur_inconnu", utilisateur[:40], route=route)
        raise HTTPException(401, "Utilisateur inconnu")
    if cout and not quota.consommer(utilisateur):
        journaliser("quota_depasse", utilisateur, route=route)
        raise HTTPException(429, "Quota de demandes atteint, réessayez plus tard")
    return utilisateur


@app.get("/sante")
def sante():
    return {"statut": "ok"}


@app.post("/search")
async def search(question: str = Form(...), mode: str = Form("texte_images"), k: int = Form(5),
                 photo: UploadFile | None = File(None), x_utilisateur: str | None = Header(None)):
    utilisateur = _verifier(x_utilisateur, cout=True, route="/search")
    if mode not in MODES:
        raise HTTPException(422, f"mode doit valoir {MODES}")
    image = Image.open(io.BytesIO(await photo.read())) if photo is not None and photo.filename else None
    r = rechercher(question, utilisateur, photo=image, mode=mode, k=min(max(k, 1), 20))
    r["resultats"] = [{**{c: v for c, v in vars(x).items() if c != "texte"}, "citation": x.citation(),
                       "url_image": f"/elements/{x.element_id}/image" if x.chemin_image else None}
                      for x in r["resultats"]]
    return r


@app.post("/ask")
async def ask(question: str = Form(...), mode: str = Form("texte_images"),
              photo: UploadFile | None = File(None), x_utilisateur: str | None = Header(None)):
    """Réponse sourcée (JSON validé par le schéma ReponseMaintiDoc), citations vérifiées."""
    utilisateur = _verifier(x_utilisateur, cout=True, route="/ask")
    if mode not in MODES:
        raise HTTPException(422, f"mode doit valoir {MODES}")
    image = Image.open(io.BytesIO(await photo.read())) if photo is not None and photo.filename else None
    return repondre(question, utilisateur, photo=image, mode=mode, vlm=client_par_defaut())


@app.post("/agent/demande")
async def agent_demande(question: str = Form(...), mode: str = Form("texte_images"),
                        photo: UploadFile | None = File(None), x_utilisateur: str | None = Header(None)):
    """Lance le workflow ; s'il prépare un ticket, renvoie etape = attente_approbation et le brouillon."""
    utilisateur = _verifier(x_utilisateur, cout=True, route="/agent/demande")
    octets = await photo.read() if photo is not None and photo.filename else None
    return demarrer(graphe(), question, utilisateur, photo=octets, mode=mode)


class Decision(BaseModel):
    thread_id: str
    decision: str                       # "approuver" ou "refuser"
    title: str | None = None
    description: str | None = None


@app.post("/agent/approbation")
def agent_approbation(d: Decision, x_utilisateur: str | None = Header(None)):
    """Validation humaine du contenu EXACT affiché ; un contenu modifié repart en validation."""
    utilisateur = _verifier(x_utilisateur)
    decision = {k: v for k, v in d.model_dump().items() if k != "thread_id" and v is not None}
    try:
        return reprendre(graphe(), d.thread_id, utilisateur, decision)
    except ProprietaireInvalide:
        journaliser("acces_refuse", utilisateur, route="/agent/approbation", ressource=d.thread_id)
        raise HTTPException(403, "Cette demande appartient à un autre utilisateur")


@app.get("/elements/{element_id}/image")
def image(element_id: str, x_utilisateur: str | None = Header(None)):
    return _fichier(element_id, x_utilisateur, "image")


@app.get("/elements/{element_id}/page")
def page(element_id: str, x_utilisateur: str | None = Header(None)):
    return _fichier(element_id, x_utilisateur, "page")


def _fichier(element_id: str, x_utilisateur: str | None, quoi: str):
    utilisateur = _verifier(x_utilisateur)
    try:
        contenu, mime = lire_fichier(utilisateur, element_id, quoi)
        return Response(content=contenu, media_type=mime)
    except AccesRefuse:
        journaliser("acces_refuse", utilisateur, route=f"/elements/{{id}}/{quoi}", ressource=element_id)
        raise HTTPException(403, "Accès refusé")
    except FileNotFoundError:
        raise HTTPException(404, "Introuvable")
