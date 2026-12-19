"""Reranker (semaine 5) : reclasse les candidats fusionnés (texte + descriptions OCR/légendes) avec un
cross-encoder multilingue, avant de transmettre les meilleurs au VLM (cahier des charges, section 4.2).

MAINTIDOC_RERANKER : « aucun » (recherche du livrable 2), « origine » (modèle de base, non adapté) ou
« adapte » (modèle affiné sur eval/reranker/train.jsonl, dans models/reranker_adapte/).
Le reranker ne fait que réordonner des résultats déjà filtrés par groupes d'accès : il ne peut pas
faire apparaître un document interdit.
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Callable

from src import config


def texte_candidat(p: dict) -> str:
    """Même forme que texte_indexe (en-tête titre – document – page – équipements, puis texte)."""
    page = f"page {p['page']}" if p.get("page") else ""
    eq = p.get("equipement_id") or []
    equipements = ", ".join(eq) if eq and eq != ["generique"] else ""
    entete = f"{p.get('titre_document', '')} – {p['document_id']} {page}" + (
        f" – équipements : {equipements}" if equipements else "")
    corps = p.get("texte", "") or p.get("legende", "")
    return f"{entete}\n{corps}".strip()


class Reranker:
    def __init__(self, modele: str | Path, max_length: int = config.RERANKER_LONGUEUR):
        from sentence_transformers import CrossEncoder
        self.nom = str(modele)
        self.modele = CrossEncoder(str(modele), max_length=max_length, device="cpu")

    def scorer(self, question: str, textes: list[str]) -> list[float]:
        if not textes:
            return []
        return [float(s) for s in self.modele.predict([(question, t) for t in textes], batch_size=16,
                                                      show_progress_bar=False)]


class RerankerFactice:
    """Pour les tests : score(question, texte) fourni par une fonction."""
    def __init__(self, fonction: Callable[[str, str], float], nom: str = "factice"):
        self.fonction, self.nom = fonction, nom

    def scorer(self, question: str, textes: list[str]) -> list[float]:
        return [self.fonction(question, t) for t in textes]


def chemin_modele(nom: str) -> str | None:
    if nom in ("", "aucun", None):
        return None
    if nom == "origine":
        return config.RERANKER_BASE
    if nom == "adapte":
        if not (config.RERANKER_ADAPTE / "config.json").exists():
            raise FileNotFoundError(f"Reranker adapté absent ({config.RERANKER_ADAPTE}) : "
                                    "lancer python scripts/entrainer_reranker.py")
        return str(config.RERANKER_ADAPTE)
    return nom                                              # chemin ou nom de modèle explicite


@lru_cache(maxsize=4)
def obtenir(nom: str):
    chemin = chemin_modele(nom)
    return Reranker(chemin) if chemin else None


def reclasser(question: str, fusion: list, reranker, n: int = config.RERANKER_CANDIDATS) -> tuple[list, dict]:
    """fusion : liste (element_id, score_rrf, payload, listes) triée par RRF. Les n premiers sont
    reclassés par le cross-encoder ; les suivants gardent leur ordre. Renvoie aussi les scores."""
    tete, queue = fusion[:n], fusion[n:]
    scores = reranker.scorer(question, [texte_candidat(p) for _, _, p, _ in tete])
    ordre = sorted(range(len(tete)), key=lambda i: -scores[i])
    return [tete[i] for i in ordre] + queue, {tete[i][0]: round(scores[i], 4) for i in range(len(tete))}
