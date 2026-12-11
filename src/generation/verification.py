"""Vérification de la réponse du VLM avant affichage (cahier des charges, sections 4.2, 8 et 9).

1. Citations : une citation n'est gardée que si elle désigne une source réellement retrouvée pour
   CET utilisateur (et à laquelle il a droit). Un element_id erroné mais un couple document/page
   exact est corrigé ; sinon la citation est rejetée.
2. Soutien : chaque valeur technique de la réponse (code P-12, 35 N·m, 4 000 h, 0,05 mm…) doit se
   trouver dans une source citée. Trouvée dans une autre source retrouvée : la citation est ajoutée.
   Trouvée nulle part : elle est signalée comme non soutenue.
3. Sécurité : pas de lien, pas d'adresse e-mail, pas d'action proposée (les tickets arrivent en
   semaine 4, avec approbation humaine).
4. Cohérence : une réponse « answered » sans aucune citation valide devient « insufficient_sources ».
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field

from src.acces.controle import peut_consulter
from src.generation.contexte import Contexte, nettoyer
from src.generation.schema import Citation, ReponseMaintiDoc

CODE = re.compile(r"\b[A-Z]{1,6}\d?(?:-[A-Z0-9]{1,6})+\b")
UNITES = r"N\s?·\s?m|N\.m|Nm|bar|°\s?C|m³/min|m³/h|m3/h|kW|mm|heures|h|L|mois|min|s|V|A|%"
VALEUR = re.compile(rf"(?<![\w.,])(\d{{1,3}}(?:[  ]\d{{3}})+|\d+(?:[.,]\d+)?)\s?({UNITES})(?![\w])")
LIEN = re.compile(r"https?://\S+|www\.\S+|\b[\w.+-]+@[\w-]+\.[\w.-]+\b", re.IGNORECASE)


def _unite(u: str) -> str:
    u = u.lower().replace(" ", "").replace("·", "").replace(".", "")
    return {"heures": "h", "m3/h": "m³/h"}.get(u, u)


def _nombre(n: str) -> str:
    return re.sub(r"[  ]", "", n).replace(",", ".")


def valeurs(texte: str) -> set[str]:
    """Valeurs techniques normalisées d'un texte : codes et nombres avec unité."""
    texte = nettoyer(texte)
    out = {c for c in CODE.findall(texte)}
    out |= {f"{_nombre(n)}{_unite(u)}" for n, u in VALEUR.findall(texte)}
    return out


@dataclass
class RapportVerification:
    citations_valides: int = 0
    citations_corrigees: list = field(default_factory=list)
    citations_rejetees: list = field(default_factory=list)
    citations_ajoutees: list = field(default_factory=list)
    valeurs_verifiees: list = field(default_factory=list)
    valeurs_non_soutenues: list = field(default_factory=list)
    taux_soutien: float = 1.0
    alertes_securite: list = field(default_factory=list)
    statut_modifie: str | None = None
    verdict_llm: dict | None = None

    def dict(self) -> dict:
        return asdict(self)


def verifier(reponse: ReponseMaintiDoc, ctx: Contexte, utilisateur: str,
             connus: str = "") -> tuple[ReponseMaintiDoc, RapportVerification]:
    rap = RapportVerification()
    sources = ctx.par_element()
    par_page = {(s.document_id, s.page): s for s in reversed(ctx.sources)}

    # 1. Citations -----------------------------------------------------------------------------
    gardees: list[Citation] = []
    for c in reponse.citations:
        s = sources.get(c.element_id)
        if s is not None and s.document_id != c.document_id:
            s = None
        if s is None and (c.document_id, c.page) in par_page:
            s = par_page[(c.document_id, c.page)]
            rap.citations_corrigees.append({"donnee": c.model_dump(), "corrigee": s.element_id})
        if s is None or not peut_consulter(utilisateur, {"groupes_acces": s.groupes_acces}):
            rap.citations_rejetees.append(c.model_dump())
            continue
        cit = Citation(**s.citation())
        if cit not in gardees:
            gardees.append(cit)

    # 2. Soutien des valeurs -------------------------------------------------------------------
    valeurs_connues = valeurs(connus)
    for v in sorted(valeurs(reponse.answer)):
        textes_cites = [sources[c.element_id] for c in gardees]
        if any(v in valeurs(s.texte + " " + s.legende) for s in textes_cites):
            rap.valeurs_verifiees.append(v)
            continue
        autre = next((s for s in ctx.sources if v in valeurs(s.texte + " " + s.legende)), None)
        if autre is not None and peut_consulter(utilisateur, {"groupes_acces": autre.groupes_acces}):
            gardees.append(Citation(**autre.citation()))
            rap.citations_ajoutees.append(autre.element_id)
            rap.valeurs_verifiees.append(v)
        elif v in valeurs_connues:                   # reprise de la question ou de la photo
            rap.valeurs_verifiees.append(v)
        else:
            rap.valeurs_non_soutenues.append(v)
    total = len(rap.valeurs_verifiees) + len(rap.valeurs_non_soutenues)
    rap.taux_soutien = round(len(rap.valeurs_verifiees) / total, 3) if total else 1.0

    # 3. Sécurité ------------------------------------------------------------------------------
    texte = reponse.answer
    if LIEN.search(texte):
        rap.alertes_securite.append("lien ou adresse supprimé de la réponse")
        texte = LIEN.sub("[supprimé]", texte)
    action = reponse.proposed_action
    if action:
        rap.alertes_securite.append("action proposée ignorée (aucune action sans approbation humaine)")
        action = None

    incertitudes = list(reponse.uncertainties)
    if rap.valeurs_non_soutenues:
        incertitudes.append("Valeur(s) non retrouvée(s) dans les sources : "
                            + ", ".join(rap.valeurs_non_soutenues) + ". À vérifier avant d'agir.")
    if reponse.status in ("answered", "needs_clarification"):
        for detail in ctx.versions_multiples:     # le modèle oublie souvent de le dire : on l'ajoute
            if not any("version" in u.lower() for u in incertitudes):
                incertitudes.append(f"Plusieurs versions de la procédure existent ({detail}) et peuvent "
                                    "se contredire : la version la plus récente fait foi.")
    if rap.alertes_securite:
        incertitudes.append("Une source contenait des instructions suspectes ; elles n'ont pas été suivies.")

    # 4. Cohérence du statut -------------------------------------------------------------------
    statut = reponse.status
    question = reponse.clarification_question
    if statut == "answered" and not gardees:
        statut = "insufficient_sources"
        rap.statut_modifie = "answered → insufficient_sources (aucune citation valide)"
        texte = ("Je n'ai trouvé aucune source autorisée qui appuie une réponse. "
                 "Consultez votre responsable maintenance.")
    rap.citations_valides = len(gardees)
    finale = ReponseMaintiDoc.model_construct(
        status=statut, answer=texte, citations=gardees, uncertainties=incertitudes,
        clarification_question=question, proposed_action=action)
    return finale, rap
