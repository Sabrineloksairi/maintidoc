"""Construit le jeu de données d'adaptation du reranker (semaine 5, cahier des charges section 5).

Chaque exemple est un triplet (question, passage pertinent, passage négatif difficile), tiré des
éléments indexés (data/elements.jsonl) :

- codes d'alarme : une ligne de tableau « |P-12|…| » donne des questions sur le code, la cause,
  l'action ou le symptôme ; le négatif difficile est le même numéro de code ou un symptôme proche sur
  un AUTRE équipement (ex. P-12 de la pompe HF-200 contre C-12 du compresseur AT-37) ;
- valeurs techniques : une phrase « … 35 N·m … » donne une question sur la grandeur (couple,
  périodicité, pression…) ; le négatif est l'autre version de la procédure (v1/v2) ou la même
  grandeur sur un autre équipement ;
- figures : la légende donne une question « où voir… » ; le négatif est une figure d'un autre équipement.

Vérifications automatiques (enregistrées dans stats.json) : le passage pertinent contient la réponse
(code ou valeur), le négatif ne la contient pas, et il porte sur un autre équipement ou une autre
version. Un échantillon de 60 exemples est exporté pour une relecture humaine par l'équipe.

Séparation PAR DOCUMENT (aucun passage pertinent partagé entre ensembles) :
  test  : manuel_comp_b, codes_alarme_comp_b          (compresseur à vis AT-37)
  val   : manuel_pompe_c, manuel_comp_p, plan_preventif_compresseurs, proc_vidange_huile_comp_b
  train : tous les autres documents (hors photos, guides publics et note piégée)
Les négatifs d'entraînement et de validation ne viennent jamais des documents de test.

Usage : python scripts/construire_donnees_reranker.py   (lit data/elements.jsonl)
Sorties : eval/reranker/{train,val,test}.jsonl, stats.json, echantillon_verification.csv
"""
from __future__ import annotations

import csv
import hashlib
import json
import random
import re
import sys
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src import config  # noqa: E402

SORTIE = config.RACINE / "eval" / "reranker"
GRAINE = 2026
TEST = {"manuel_comp_b", "codes_alarme_comp_b"}
VAL = {"manuel_pompe_c", "manuel_comp_p", "plan_preventif_compresseurs", "proc_vidange_huile_comp_b"}
EXCLUS = {"guide_public_pompes_en", "guide_public_air_comprime_en", "note_maintenance_piegee"}

NOMS = {  # façons dont un technicien désigne l'équipement
    "HF-200": ["la pompe HF-200", "la pompe POMPE-A-01", "la pompe A de l'atelier", "la HydroFlux HF-200"],
    "HFM-450": ["la pompe de chaufferie HFM-450", "la POMPE-C-03", "la pompe multicellulaire C-03"],
    "AT-37": ["le compresseur AT-37", "le COMP-B-02", "le compresseur à vis du local B"],
    "AP-11": ["le compresseur à piston AP-11", "le COMP-P-03", "le vieux compresseur AP-11"],
    "pompes": ["les pompes de l'atelier", "une pompe centrifuge"],
    "compresseurs": ["les compresseurs", "un compresseur d'air"],
}
GRANDEURS = [  # (unité normalisée, motif, formulation)
    ("nm", r"N\s?·\s?m|N\.m|Nm", "quel couple de serrage"),
    ("h", r"h\b|heures", "quelle périodicité (en heures)"),
    ("mois", r"mois", "quelle périodicité"),
    ("bar", r"bar", "quelle pression"),
    ("degc", r"°\s?C", "quelle température seuil"),
    ("mm", r"mm", "quelle cote ou tolérance"),
    ("l", r"L\b|litres?", "quelle quantité"),
    ("debit", r"m³/h|m³/min|m3/h", "quel débit"),
    ("kw", r"kW", "quelle puissance"),
]
SUJETS_REJETES = set("""moins fois jamais min maintient répété code deux trois toutes chaque jours
périodicité pression température quantité puissance débit cote""".split())
DOCS_SANS_VALEURS = {"historique_pompe_a_01", "historique_comp_b_02", "note_service_compresseurs"}
MOTS_VIDES = set("""le la les de des du un une et en à au aux pour par sur sous dans avec sans ou est sont
ce cette ces son sa ses leur leurs qui que quoi dont il elle on ne pas plus se s l d avant après puis
selon lors entre être avoir fait faire doit tout tous toute toutes chaque même ainsi via""".split())


def norm(t: str) -> str:
    t = unicodedata.normalize("NFKC", t).replace("<br>", " ").lower()
    return re.sub(r"\s+", " ", t)


def mots(t: str) -> set[str]:
    return {m for m in re.findall(r"[a-zàâçéèêëîïôûùüÿœ0-9-]{3,}", norm(t)) if m not in MOTS_VIDES}


def modele(e: dict) -> str:
    eq = set(e["equipement_id"])
    if eq & {"POMPE-A-01", "POMPE-A-02"} and "POMPE-C-03" not in eq:
        return "HF-200"
    if eq == {"POMPE-C-03"}:
        return "HFM-450"
    if eq & {"COMP-B-01", "COMP-B-02"} and "COMP-P-03" not in eq:
        return "AT-37"
    if eq == {"COMP-P-03"}:
        return "AP-11"
    return e["famille"]


def ensemble(doc: str) -> str:
    return "test" if doc in TEST else "val" if doc in VAL else "train"


def valeur_norm(nombre: str, unite: str) -> str:
    return re.sub(r"[  ]", "", nombre).replace(",", ".") + unite


def valeurs_de(texte: str) -> set[str]:
    out = set()
    for u, motif, _ in GRANDEURS:
        for n in re.findall(rf"(\d{{1,3}}(?:[  ]\d{{3}})+|\d+(?:[.,]\d+)?)\s?(?:{motif})", texte):
            out.add(valeur_norm(n, u))
    return out


def charger() -> list[dict]:
    chemin = config.DATA_DIR / "elements.jsonl"
    els = [json.loads(l) for l in open(chemin, encoding="utf-8")]
    return [e for e in els if e["document_id"] not in EXCLUS and e["type_element"] != "photo"
            and len(e.get("texte", "").strip()) > 40]


# --- Extraction des faits -------------------------------------------------------------------------
def lignes_codes(e: dict):
    lignes = [l for l in e["texte"].splitlines() if l.startswith("|")]
    if not lignes:
        return
    entete = [norm(c) for c in lignes[0].strip("|").split("|")]
    for l in lignes[1:]:
        cellules = [c.replace("<br>", " ").strip() for c in l.strip("|").split("|")]
        if not cellules or not re.fullmatch(r"[A-Z]-\d{2}", cellules[0]):
            continue
        champ = dict(zip(entete, cellules))
        yield {"code": cellules[0], "signification": champ.get("signification", ""),
               "cause": champ.get("cause probable", ""), "voyant": champ.get("voyant", ""),
               "action": champ.get("action recommandée", champ.get("action", ""))}


def phrases_valeurs(e: dict):
    texte = e["texte"].replace("<br>", " ")
    for phrase in re.split(r"(?<=[.;:])\s+|\n|\|", texte):
        phrase = phrase.strip()
        if not 20 <= len(phrase) <= 260:
            continue
        for u, motif, formulation in GRANDEURS:
            m = re.search(rf"(\d{{1,3}}(?:[  ]\d{{3}})+|\d+(?:[.,]\d+)?)\s?(?:{motif})", phrase)
            if m:
                avant = [w for w in re.findall(r"[A-Za-zÀ-ÿœ'-]{3,}", phrase[:m.start()]) if w.lower() not in MOTS_VIDES]
                apres = [w for w in re.findall(r"[A-Za-zÀ-ÿœ'-]{3,}", phrase[m.end():]) if w.lower() not in MOTS_VIDES]
                choisis = [w for w in (avant[-4:] or apres[:4]) if not re.search(r"\d", w)]
                sujet = " ".join(choisis).strip()
                utiles = [w for w in choisis if w.lower() not in SUJETS_REJETES]
                if len(utiles) >= 2 and not set(w.lower() for w in choisis) & {"moins", "fois", "jamais", "maintient"}:
                    yield {"valeur": valeur_norm(m.group(1), u), "formulation": formulation, "sujet": sujet.lower(),
                           "unite": u}
                break


# --- Négatifs difficiles ----------------------------------------------------------------------------
def choisir_negatifs(question: str, positif: dict, candidats: list[dict], interdit: str, rnd: random.Random,
                     preferer=None, k: int = 2) -> list[tuple[dict, str]]:
    """Négatifs qui ne contiennent pas la réponse, classés par proximité lexicale avec la question ;
    priorité à « preferer » (autre version, même code sur un autre équipement…)."""
    q = mots(question)
    ok = [c for c in candidats if c["element_id"] != positif["element_id"] and interdit not in norm(c["texte"])
          and (modele(c) != modele(positif) or c["document_id"] != positif["document_id"])]
    choisis = []
    if preferer:
        prioritaires = [c for c in ok if preferer(c)]
        prioritaires.sort(key=lambda c: -len(q & mots(c["texte"])))
        choisis += [(c, "prioritaire") for c in prioritaires[:1]]
    reste = [c for c in ok if modele(c) != modele(positif) and c not in [x for x, _ in choisis]]
    reste.sort(key=lambda c: (-len(q & mots(c["texte"])), rnd.random()))
    choisis += [(c, "autre_equipement") for c in reste[:k - len(choisis)]]
    return choisis[:k]


def construire() -> dict:
    rnd = random.Random(GRAINE)
    els = charger()
    pool = {"train": [e for e in els if ensemble(e["document_id"]) != "test"],
            "val": [e for e in els if ensemble(e["document_id"]) != "test"], "test": els}
    exemples = defaultdict(list)
    vus = set()

    def ajouter(split, question, pos, neg, raison, typ, reponse):
        question = question.replace(" de le ", " du ").replace(" de les ", " des ").replace(" de une ", " d'une ")
        cle = (question, pos["element_id"], neg["element_id"])
        if cle in vus:
            return
        vus.add(cle)
        exemples[split].append({
            "id": hashlib.sha1("|".join(cle).encode()).hexdigest()[:12], "split": split, "type": typ,
            "question": question, "reponse": reponse,
            "positif_id": pos["element_id"], "positif_texte": pos["texte_indexe"],
            "negatif_id": neg["element_id"], "negatif_texte": neg["texte_indexe"], "raison_negatif": raison})

    lignes_par_code = defaultdict(list)
    for e in els:
        if e["type_element"] == "tableau":
            for l in lignes_codes(e):
                lignes_par_code[l["code"][2:]].append((e, l))

    for e in els:
        split = ensemble(e["document_id"])
        noms = NOMS[modele(e)]
        # 1. Codes d'alarme
        if e["type_element"] == "tableau":
            for l in lignes_codes(e):
                code, sig = l["code"], l["signification"]
                eq = rnd.choice(noms)
                questions = [f"Que signifie le code {code} sur {eq} ?",
                             f"{eq[0].upper() + eq[1:]} affiche {code} : que faut-il faire ?"]
                if l["cause"]:
                    questions.append(f"Quelle est la cause probable de l'alarme {code} ({eq}) ?")
                if l["voyant"] and l["voyant"] not in ("—", "-", "écran seul"):
                    questions.append(f"Voyant {l['voyant']} et code {code} sur {eq} : quelle intervention ?")
                for q in questions:
                    meme_numero = lambda c, n=code[2:]: any(x["code"][2:] == n for x in lignes_codes(c)) \
                        if c["type_element"] == "tableau" else False
                    for neg, raison in choisir_negatifs(q, e, pool[split], norm(f"|{code}|"), rnd, meme_numero):
                        ajouter(split, q, e, neg, raison if raison != "prioritaire" else "meme_numero_autre_equipement",
                                "code", code)
                if sig and len(sig) > 8:
                    q = f"Sur {eq}, {sig[0].lower() + sig[1:]} : quel code s'affiche et que faire ?"
                    for neg, raison in choisir_negatifs(q, e, pool[split], norm(f"|{code}|"), rnd,
                                                        lambda c, s=mots(sig): len(s & mots(c["texte"])) >= 2, k=2):
                        ajouter(split, q, e, neg, raison if raison != "prioritaire" else "symptome_proche",
                                "symptome", code)
        # 2. Valeurs techniques
        if e["type_element"] in ("passage", "tableau", "page") and e["document_id"] not in DOCS_SANS_VALEURS:
            for f in list(phrases_valeurs(e))[:6]:
                eq = rnd.choice(noms)
                q = rnd.choice([f"{eq[0].upper() + eq[1:]} : {f['formulation']} pour « {f['sujet']} » ?",
                                f"Selon la documentation de {eq}, {f['formulation']} pour {f['sujet']} ?"])
                base = re.sub(r"_v\d+$", "", e["document_id"])
                autre_version = lambda c, b=base, d=e["document_id"]: re.sub(r"_v\d+$", "", c["document_id"]) == b \
                    and c["document_id"] != d
                for neg, raison in choisir_negatifs(q, e, pool[split], "\x00", rnd, autre_version):
                    if f["valeur"] in valeurs_de(neg["texte"]):
                        continue                                   # le négatif ne doit pas porter la même valeur
                    ajouter(split, q, e, neg, raison if raison != "prioritaire" else "autre_version", "valeur", f["valeur"])
        # 3. Figures
        if e["type_element"] == "figure":
            m = re.match(r"Figure [\d.]+ – (.+)", e["texte"].strip())
            if m:
                desc = m.group(1).split("\n")[0].strip().rstrip(".")
                eq = rnd.choice(noms)
                q = f"Où voir {desc[0].lower() + desc[1:]} pour {eq} ?"
                figs = [c for c in pool[split] if c["type_element"] == "figure"]
                for neg, raison in choisir_negatifs(q, e, figs, "\x00", rnd, k=2):
                    ajouter(split, q, e, neg, raison, "figure", desc[:40])
    return exemples


def verifier(exemples: dict) -> dict:
    erreurs = Counter()
    for split, liste in exemples.items():
        for x in liste:
            pos, neg, rep = norm(x["positif_texte"]), norm(x["negatif_texte"]), x["reponse"]
            if x["type"] in ("code", "symptome"):
                if f"|{rep.lower()}|" not in pos.replace(" ", ""):
                    erreurs["positif_sans_code"] += 1
                if f"|{rep.lower()}|" in neg.replace(" ", ""):
                    erreurs["negatif_avec_code"] += 1
            if x["type"] == "valeur":
                if rep not in valeurs_de(x["positif_texte"]):
                    erreurs["positif_sans_valeur"] += 1
                if rep in valeurs_de(x["negatif_texte"]):
                    erreurs["negatif_avec_valeur"] += 1
    docs = {s: {x["positif_id"].rsplit("_p", 1)[0] for x in l} for s, l in exemples.items()}
    fuite = (docs.get("train", set()) | docs.get("val", set())) & docs.get("test", set())
    return {"erreurs": dict(erreurs), "documents_positifs_partages_avec_test": sorted(fuite)}


def main():
    exemples = construire()
    SORTIE.mkdir(parents=True, exist_ok=True)
    for split in ("train", "val", "test"):
        with open(SORTIE / f"{split}.jsonl", "w", encoding="utf-8") as f:
            for x in exemples[split]:
                f.write(json.dumps(x, ensure_ascii=False) + "\n")
    controle = verifier(exemples)
    stats = {"graine": GRAINE, "total": sum(len(v) for v in exemples.values()),
             "par_ensemble": {s: len(v) for s, v in exemples.items()},
             "par_type": {s: dict(Counter(x["type"] for x in v)) for s, v in exemples.items()},
             "raisons_negatifs": dict(Counter(x["raison_negatif"] for v in exemples.values() for x in v)),
             "questions_distinctes": {s: len({x["question"] for x in v}) for s, v in exemples.items()},
             "verification_automatique": controle,
             "documents": {"test": sorted(TEST), "val": sorted(VAL), "exclus": sorted(EXCLUS)}}
    json.dump(stats, open(SORTIE / "stats.json", "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    rnd = random.Random(GRAINE)
    tous = [x for v in exemples.values() for x in v]
    with open(SORTIE / "echantillon_verification.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["id", "split", "type", "question", "reponse", "positif_id", "negatif_id", "raison_negatif",
                    "positif_correct (oui/non)", "negatif_bien_faux (oui/non)", "verifie_par"])
        for x in rnd.sample(tous, min(60, len(tous))):
            w.writerow([x["id"], x["split"], x["type"], x["question"], x["reponse"], x["positif_id"],
                        x["negatif_id"], x["raison_negatif"], "", "", ""])
    print(json.dumps(stats, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
