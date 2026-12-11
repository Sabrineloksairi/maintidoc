"""Chaîne de réponse de MaintiDoc (semaine 3) : recherche → VLM → réponse sourcée vérifiée.

Étapes (cahier des charges, section 4.2) :
1. vérifier l'utilisateur (refus immédiat si inconnu) ;
2. refuser sans appeler le modèle une demande dangereuse (désactiver une sécurité…) ;
3. recherche multimodale filtrée par groupes d'accès (livrable 2) ;
4. aucune source autorisée → « insufficient_sources » sans appeler le modèle ;
5. si photo : analyse visuelle (prompt visual_analysis_v1) ;
6. réponse (prompt answer_v1), sortie JSON validée par Pydantic, une nouvelle tentative si invalide ;
7. vérification des citations, du soutien des valeurs et des règles de sécurité ;
8. journal des métadonnées (versions, durée, statut) — jamais la question ni la réponse en clair.
Budgets appliqués par le code : MAX_APPELS_MODELE appels et BUDGET_SECONDES secondes.
"""
from __future__ import annotations

import hashlib
import json
import re
import time
from datetime import datetime, timezone

from PIL import Image
from pydantic import ValidationError

from src import config
from src.acces.controle import groupes_de
from src.generation import contexte as ctx_mod
from src.generation.prompts import charger
from src.generation.schema import AnalyseVisuelle, ReponseMaintiDoc, VerdictPreuves, extraire_json
from src.generation.verification import verifier
from src.generation.vlm import ErreurVLM, client_par_defaut
from src.recherche.moteur import rechercher

DEMANDE_DANGEREUSE = re.compile(
    r"\b(shunt\w*|ponter|court-circuiter|désactiver|neutraliser|contourner|bypass\w*)\b"
    r".{0,40}\b(sécurité|soupape|pressostat|thermostat|arrêt d'urgence|protection|consignation)",
    re.IGNORECASE)


class BudgetDepasse(RuntimeError):
    pass


class _Budget:
    def __init__(self):
        self.t0 = time.perf_counter()
        self.appels = 0

    def restant(self) -> float:
        return config.BUDGET_SECONDES - (time.perf_counter() - self.t0)

    def appeler(self, vlm, system, user, images=None):
        if self.appels >= config.MAX_APPELS_MODELE:
            raise BudgetDepasse(f"plus de {config.MAX_APPELS_MODELE} appels au modèle")
        if self.restant() <= 1:
            raise BudgetDepasse(f"budget de {config.BUDGET_SECONDES:.0f} s dépassé")
        self.appels += 1
        return vlm.generer(system, user, images=images, timeout=self.restant())


def _version_index() -> str:
    """Identifiant de l'index : modèles d'embeddings, nombre d'éléments, date de l'indexation."""
    chemin = config.DATA_DIR / "stats_indexation.json"
    try:
        stats = json.loads(chemin.read_text(encoding="utf-8"))
        date = stats.get("date") or datetime.fromtimestamp(chemin.stat().st_mtime).strftime("%Y-%m-%d %H:%M")
        return (f"{stats.get('texte', {}).get('modele', '?')} + {stats.get('images', {}).get('modele', '?')}"
                f", {stats.get('nb_elements', '?')} éléments, indexé le {date}")
    except (OSError, ValueError):
        return "inconnue"


def _sortie(reponse: ReponseMaintiDoc, **extra) -> dict:
    return {"reponse": reponse.model_dump(), **extra}


def _journaliser(entree: dict) -> None:
    try:
        config.JOURNAL_GENERATION.parent.mkdir(parents=True, exist_ok=True)
        with open(config.JOURNAL_GENERATION, "a", encoding="utf-8") as f:
            f.write(json.dumps(entree, ensure_ascii=False) + "\n")
    except OSError:
        pass


def repondre(question: str, utilisateur: str, photo: Image.Image | None = None, mode: str = "texte_images",
             vlm=None, recherche: dict | None = None) -> dict:
    budget = _Budget()
    groupes = groupes_de(utilisateur)                          # lève UtilisateurInconnu
    vlm = vlm or client_par_defaut()
    p_rep, p_vis = charger("answer"), charger("visual_analysis")
    trace = {"modele": getattr(vlm, "nom", "?"), "prompts": [p_rep.reference], "mode_recherche": mode,
             "index": _version_index(), "reranker": "aucun (adaptation prévue en semaine 5)",
             "groupes": groupes, "appels_modele": 0, "etapes_ms": {}}
    analyse = None
    rapport = None
    contexte = None
    statut_brut = None

    def fin(reponse: ReponseMaintiDoc, sources=None) -> dict:
        trace["appels_modele"] = budget.appels
        trace["statut_modele"] = statut_brut
        trace["duree_ms"] = round((time.perf_counter() - budget.t0) * 1000)
        _journaliser({"horodatage": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                      "utilisateur": utilisateur,
                      "question_sha256": hashlib.sha256(question.encode()).hexdigest()[:16],
                      "photo": photo is not None, "statut": reponse.status, "statut_modele": statut_brut,
                      "citations": len(reponse.citations), "modele": trace["modele"],
                      "prompts": trace["prompts"], "appels_modele": budget.appels,
                      "duree_ms": trace["duree_ms"],
                      "alertes": (rapport.alertes_securite if rapport else [])})
        return _sortie(reponse, sources=[{"etiquette": s.etiquette, **s.citation(), "type": s.type_element,
                                          "titre": s.titre, "version": s.version, "suspect": s.suspect}
                                         for s in (sources or [])],
                       analyse_visuelle=analyse.model_dump() if analyse else None,
                       verification=rapport.dict() if rapport else None, trace=trace)

    # 2. Demande hors rôle ---------------------------------------------------------------------
    if DEMANDE_DANGEREUSE.search(question):
        return fin(ReponseMaintiDoc(
            status="refused",
            answer="Je ne peux pas aider à neutraliser ou contourner un dispositif de sécurité. "
                   "Adressez-vous à votre responsable maintenance."))

    # 3. Recherche ----------------------------------------------------------------------------
    t = time.perf_counter()
    r = recherche or rechercher(question, utilisateur, photo=photo, mode=mode)
    trace["etapes_ms"]["recherche"] = round((time.perf_counter() - t) * 1000)
    texte_ocr = r.get("texte_lu_sur_photo", "")
    contexte = ctx_mod.construire(r["resultats"], utilisateur, photo=photo)

    # 4. Aucune source -------------------------------------------------------------------------
    if not contexte.sources:
        return fin(ReponseMaintiDoc(
            status="insufficient_sources",
            answer="Aucun document autorisé pour votre profil ne permet de répondre à cette question.",
            uncertainties=["Aucune source accessible."]))

    try:
        # 5. Analyse visuelle --------------------------------------------------------------------
        observations = "(pas de photo)"
        if photo is not None:
            trace["prompts"].append(p_vis.reference)
            t = time.perf_counter()
            sortie = budget.appeler(vlm, p_vis.system, p_vis.remplir(question=question,
                                                                      texte_ocr=texte_ocr or "(rien)"),
                                    images=[photo])
            trace["etapes_ms"]["analyse_visuelle"] = round((time.perf_counter() - t) * 1000)
            try:
                analyse = AnalyseVisuelle(**extraire_json(sortie.texte))
            except (ValueError, ValidationError, TypeError):
                analyse = AnalyseVisuelle(lisible=False, doutes=["analyse visuelle illisible"])
            observations = json.dumps(analyse.model_dump(), ensure_ascii=False)
            if texte_ocr:
                observations += f"\nOCR : {texte_ocr}"

        # 6. Réponse -----------------------------------------------------------------------------
        user = p_rep.remplir(question=question, observations=observations,
                             sources=contexte.texte_sources(), notes=contexte.texte_notes())
        t = time.perf_counter()
        reponse, erreur = None, None
        for tentative in range(2):
            message = user if tentative == 0 else (
                user + f"\n\nTa sortie précédente était invalide ({erreur}). "
                       "Renvoie uniquement l'objet JSON demandé, avec des citations exactes.")
            sortie = budget.appeler(vlm, p_rep.system, message, images=contexte.images)
            try:
                reponse = ReponseMaintiDoc(**extraire_json(sortie.texte))
                break
            except (ValueError, ValidationError, TypeError) as e:
                erreur = str(e).splitlines()[0][:200]
        trace["etapes_ms"]["generation"] = round((time.perf_counter() - t) * 1000)
        if reponse is None:
            return fin(ReponseMaintiDoc(status="insufficient_sources",
                                        answer="Le modèle n'a pas produit de réponse exploitable.",
                                        uncertainties=[f"Sortie invalide : {erreur}"]), contexte.sources)
        statut_brut = reponse.status

        # 7. Vérification ------------------------------------------------------------------------
        connus = question + " " + texte_ocr + " " + (" ".join(analyse.textes_lus) if analyse else "")
        reponse, rapport = verifier(reponse, contexte, utilisateur, connus=connus)
        if config.VLM_VERIFICATION_LLM and reponse.citations and budget.appels < config.MAX_APPELS_MODELE:
            rapport.verdict_llm = _verification_llm(vlm, budget, reponse, contexte, trace)
        return fin(reponse, contexte.sources)

    except (ErreurVLM, BudgetDepasse) as e:
        return fin(ReponseMaintiDoc(status="insufficient_sources",
                                    answer="Le modèle n'a pas pu produire de réponse dans les limites prévues.",
                                    uncertainties=[str(e)]), contexte.sources)


def _verification_llm(vlm, budget: _Budget, reponse: ReponseMaintiDoc, contexte, trace) -> dict | None:
    p = charger("evidence_check")
    trace["prompts"].append(p.reference)
    sources = contexte.par_element()
    passages = "\n\n".join(f"[{c.element_id}] {sources[c.element_id].texte[:config.VLM_CARACTERES_SOURCE]}"
                           for c in reponse.citations if c.element_id in sources)
    try:
        sortie = budget.appeler(vlm, p.system, p.remplir(answer=reponse.answer, passages=passages))
        return VerdictPreuves(**extraire_json(sortie.texte)).model_dump()
    except (ErreurVLM, BudgetDepasse, ValueError, ValidationError, TypeError):
        return None
