"""Sorties structurées de MaintiDoc (cahier des charges, section 7), validées avec Pydantic.

- ReponseMaintiDoc : la réponse finale (même forme que l'exemple du cahier des charges) ;
- AnalyseVisuelle  : la sortie du prompt visual_analysis ;
- VerdictPreuves   : la sortie facultative du prompt evidence_check.
"""
from __future__ import annotations

import json
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

Statut = Literal["answered", "needs_clarification", "insufficient_sources", "refused"]


class Citation(BaseModel):
    model_config = ConfigDict(extra="ignore")
    document_id: str = Field(min_length=1)
    page: int | None = None
    element_id: str = Field(min_length=1)

    @field_validator("page", mode="before")
    @classmethod
    def _page(cls, v):
        if v in (None, "", "null"):
            return None
        if isinstance(v, str):                       # « p.12 », « 12 »
            m = re.search(r"\d+", v)
            return int(m.group()) if m else None
        return v


class ReponseMaintiDoc(BaseModel):
    model_config = ConfigDict(extra="ignore")
    status: Statut
    answer: str = Field(min_length=1)
    citations: list[Citation] = Field(default_factory=list)
    uncertainties: list[str] = Field(default_factory=list)
    clarification_question: str | None = None
    proposed_action: str | None = None

    @field_validator("uncertainties", mode="before")
    @classmethod
    def _liste(cls, v):
        if v is None:
            return []
        return [v] if isinstance(v, str) else v

    @model_validator(mode="after")
    def _coherence(self):
        if self.status == "answered" and not self.citations:
            raise ValueError("une réponse « answered » doit citer au moins une source")
        if self.status == "needs_clarification" and not (self.clarification_question or "").strip():
            raise ValueError("« needs_clarification » exige une clarification_question")
        return self


class AnalyseVisuelle(BaseModel):
    model_config = ConfigDict(extra="ignore")
    lisible: bool = True
    equipement_identifie: str | None = None
    textes_lus: list[str] = Field(default_factory=list)
    voyants: list[str] = Field(default_factory=list)
    observations: list[str] = Field(default_factory=list)
    doutes: list[str] = Field(default_factory=list)


class Verdict(BaseModel):
    element_id: str
    soutient: bool
    raison: str = ""


class VerdictPreuves(BaseModel):
    verdicts: list[Verdict] = Field(default_factory=list)
    affirmations_non_soutenues: list[str] = Field(default_factory=list)


class BrouillonTicket(BaseModel):
    """Brouillon de ticket (prompt ticket_draft_v1), montré à l'utilisateur avant toute création."""
    model_config = ConfigDict(extra="ignore")
    equipment_id: str = Field(min_length=3)
    title: str = Field(min_length=5, max_length=120)
    description: str = Field(min_length=10, max_length=2000)
    priorite: Literal["basse", "normale", "haute"] = "normale"
    references: list[str] = Field(default_factory=list)
    doublon_probable: bool = False

    @field_validator("references", mode="before")
    @classmethod
    def _refs(cls, v):
        if v is None:
            return []
        return [v] if isinstance(v, str) else [str(x) for x in v]


def extraire_json(texte: str) -> dict:
    """Premier objet JSON d'une sortie de modèle (tolère ```json … ``` et du texte autour)."""
    texte = texte.strip()
    texte = re.sub(r"^```(?:json)?\s*|\s*```$", "", texte)
    try:
        return json.loads(texte)
    except json.JSONDecodeError:
        pass
    debut = texte.find("{")
    while debut != -1:
        profondeur = 0
        dans_chaine = echappe = False
        for i in range(debut, len(texte)):
            c = texte[i]
            if dans_chaine:
                if echappe:
                    echappe = False
                elif c == "\\":
                    echappe = True
                elif c == '"':
                    dans_chaine = False
            elif c == '"':
                dans_chaine = True
            elif c == "{":
                profondeur += 1
            elif c == "}":
                profondeur -= 1
                if profondeur == 0:
                    try:
                        return json.loads(texte[debut:i + 1])
                    except json.JSONDecodeError:
                        break
        debut = texte.find("{", debut + 1)
    raise ValueError("aucun objet JSON valide dans la sortie du modèle")
