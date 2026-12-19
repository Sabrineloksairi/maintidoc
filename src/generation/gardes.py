"""Garde-fous déterministes appliqués autour du VLM (ajoutés après l'évaluation du 18/12).

Le modèle 7B quantifié suit mal certaines consignes du prompt ; ces contrôles ne dépendent pas de lui :
- netteté de la photo : variance du laplacien (image en niveaux de gris réduite à 768 px). Sous le seuil,
  la photo est jugée floue : le système ne doit pas identifier l'équipement d'après elle (Q05, Q20) ;
- équipement de la question : si la question nomme un repère (POMPE-C-03) ou un modèle (HFM-450), au
  moins une source citée doit concerner cet équipement d'après corpus/inventaire.csv (Q08, Q16).
"""
from __future__ import annotations

import csv
import re
from functools import lru_cache

import numpy as np
import yaml
from PIL import Image

from src import config

REPERE = re.compile(r"\b(?:POMPE|COMP)-[A-Z]-\d{2}\b")


def nettete(image: Image.Image, taille: int = 768) -> float:
    """Variance du laplacien 4-voisins : faible pour une image floue (photos du corpus : < 100 floues, > 400 nettes)."""
    im = image.convert("L")
    im.thumbnail((taille, taille))
    a = np.asarray(im, dtype=np.float64)
    lap = -4 * a[1:-1, 1:-1] + a[:-2, 1:-1] + a[2:, 1:-1] + a[1:-1, :-2] + a[1:-1, 2:]
    return float(lap.var())


@lru_cache(maxsize=1)
def _modeles() -> dict[str, set[str]]:
    with open(config.RACINE / "config" / "equipements.yaml", encoding="utf-8") as f:
        return {m.upper(): set(r) for m, r in yaml.safe_load(f)["modeles"].items()}


@lru_cache(maxsize=1)
def _equipements_documents() -> dict[str, set[str]]:
    with open(config.CORPUS_DIR / "inventaire.csv", encoding="utf-8") as f:
        return {r["document_id"]: {e.strip() for e in r["equipement_id"].split(";")
                                   if e.strip() and e.strip() != "generique"}
                for r in csv.DictReader(f)}


def equipements_question(texte: str) -> set[str]:
    """Repères d'équipement nommés dans la question (directement ou par leur modèle)."""
    haut = texte.upper()
    trouves = set(REPERE.findall(haut))
    for modele, reperes in _modeles().items():
        if re.search(rf"\b{re.escape(modele)}\b", haut):
            trouves |= reperes
    return trouves


def concerne(document_id: str, equipements: set[str]) -> bool:
    if document_id.startswith("mcp_historique_"):            # historique MCP d'un équipement précis
        return document_id.removeprefix("mcp_historique_") in equipements
    return bool(_equipements_documents().get(document_id, set()) & equipements)
