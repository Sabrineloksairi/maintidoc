"""Évaluation du reranker (semaine 5) : sans reranker / reranker d'origine / reranker adapté.

A. Classement sur l'ensemble de TEST (documents jamais vus à l'entraînement) : pour chaque question,
   ses passages pertinents, ses négatifs difficiles et 12 distracteurs tirés du corpus sont classés
   par (1) la similarité BGE-M3 seule, (2) le cross-encoder d'origine, (3) le cross-encoder adapté.
B. Recherche complète sur les 20 questions de eval/questions_test.csv (Qdrant doit tourner) :
   Recall@5, MRR@10 et nDCG@5 avec MAINTIDOC_RERANKER = aucun / origine / adapte.

Usage : python scripts/evaluer_reranker.py [--sans-recherche]
Sortie : eval/reranker/resultats.json (+ affichage du tableau)
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import random
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src import config  # noqa: E402
from src.recherche.evaluation import ndcg_at_k, parser_attendus, rang_premier_bon  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
from construire_donnees_reranker import valeurs_de  # noqa: E402

DONNEES = config.RACINE / "eval" / "reranker"
CONFIGS = ["aucun", "origine", "adapte"]


def classement_test(n_distracteurs: int = 12, graine: int = 2026) -> dict:
    import numpy as np
    from src.indexation.embeddings import encodeur_texte
    from src.recherche.reranker import obtenir

    elements = {e["element_id"]: e for e in map(json.loads, open(config.DATA_DIR / "elements.jsonl", encoding="utf-8"))}
    triplets = [json.loads(l) for l in open(DONNEES / "test.jsonl", encoding="utf-8")]
    rnd = random.Random(graine)
    questions: dict[str, dict] = {}
    for t in triplets:
        g = questions.setdefault(t["question"], {"pos": set(), "cands": set(), "reponse": t["reponse"],
                                                 "type": t["type"]})
        g["pos"].add(t["positif_id"])
        g["cands"] |= {t["positif_id"], t["negatif_id"]}
    tous = [e for e in elements.values() if e["type_element"] != "photo"]
    for g in questions.values():
        rep = g["reponse"].lower()

        def porte_la_reponse(e):                 # un distracteur ne doit pas contenir la réponse
            if g["type"] in ("code", "symptome"):
                return f"|{rep}|" in e["texte"].lower().replace(" ", "")
            if g["type"] == "valeur":
                return g["reponse"] in valeurs_de(e["texte"])
            return e["document_id"] == elements[next(iter(g["pos"]))]["document_id"]
        libres = [e["element_id"] for e in tous if e["element_id"] not in g["cands"] and not porte_la_reponse(e)]
        g["cands"] |= set(rnd.sample(libres, n_distracteurs))

    # Sans reranker : similarité BGE-M3. Chaque passage n'est encodé qu'UNE fois (≈ 200 au lieu de 2 600).
    print("  chargement de BGE-M3…", flush=True)
    enc = encodeur_texte()
    ids_uniques = sorted(set().union(*(g["cands"] for g in questions.values())))
    print(f"  encodage de {len(ids_uniques)} passages et {len(questions)} questions…", flush=True)
    vec_passages = dict(zip(ids_uniques, enc.encoder([elements[i]["texte_indexe"] for i in ids_uniques])))
    vec_questions = dict(zip(questions, enc.encoder(list(questions))))
    res = {}
    for nom in ("aucun", "origine", "adapte"):
        rr = None
        if nom != "aucun":
            print(f"  chargement du reranker « {nom} »…", flush=True)
            rr = obtenir(nom)
        t0, mrr, ndcg = time.perf_counter(), 0.0, 0.0
        for n_q, (q, g) in enumerate(questions.items(), 1):
            ids = sorted(g["cands"])
            if rr is None:
                scores = [float(np.dot(vec_passages[i], vec_questions[q])) for i in ids]
            else:
                scores = rr.scorer(q, [elements[i]["texte_indexe"] for i in ids])
                if n_q % 25 == 0:
                    print(f"    {nom} : {n_q}/{len(questions)} questions", flush=True)
            ordre = [ids[i] for i in sorted(range(len(ids)), key=lambda i: -scores[i])]
            rang = next((i for i, x in enumerate(ordre, 1) if x in g["pos"]), None)
            mrr += 1 / rang if rang and rang <= 10 else 0
            dcg = sum(1 / math.log2(i + 1) for i, x in enumerate(ordre[:5], 1) if x in g["pos"])
            ndcg += dcg / sum(1 / math.log2(i + 1) for i in range(1, min(len(g["pos"]), 5) + 1))
        n = len(questions)
        res[nom] = {"questions": n, "ndcg@5": round(ndcg / n, 4), "mrr@10": round(mrr / n, 4),
                    "duree_s": round(time.perf_counter() - t0, 1)}
        print(f"  A. test  {nom:8} nDCG@5 {res[nom]['ndcg@5']:.3f}  MRR@10 {res[nom]['mrr@10']:.3f}", flush=True)
    return res


def recherche_20_questions() -> dict:
    from PIL import Image
    from src.recherche.moteur import rechercher
    questions = list(csv.DictReader(open(config.RACINE / "eval" / "questions_test.csv", encoding="utf-8")))
    res = {}
    for nom in CONFIGS:
        rangs, ndcgs, t0 = [], [], time.perf_counter()
        for q in questions:
            attendus = parser_attendus(q["elements_attendus"])
            if not attendus:
                continue
            photo = Image.open(config.RACINE / "eval" / q["photo"]) if q["photo"] else None
            r = rechercher(q["question"], q["utilisateur"], photo=photo, mode="texte_images", k=10, reranker=nom)
            liste = [vars(x) for x in r["resultats"]]
            rangs.append(rang_premier_bon(liste, attendus))
            ndcgs.append(ndcg_at_k(liste, attendus, 5))
        n = len(rangs)
        res[nom] = {"questions": n, "recall@5": round(sum(1 for x in rangs if x and x <= 5) / n, 3),
                    "mrr@10": round(sum(1 / x for x in rangs if x and x <= 10) / n, 3),
                    "ndcg@5": round(sum(ndcgs) / n, 3), "duree_moyenne_s": round((time.perf_counter() - t0) / n, 2)}
        print(f"  B. 20 q. {nom:8} Recall@5 {res[nom]['recall@5']:.3f}  MRR@10 {res[nom]['mrr@10']:.3f}  "
              f"nDCG@5 {res[nom]['ndcg@5']:.3f}  ({res[nom]['duree_moyenne_s']} s/question)")
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sans-recherche", action="store_true", help="ne fait que la partie A (pas besoin de Qdrant)")
    args = ap.parse_args()
    print("A. Classement sur l'ensemble de test (documents non vus)")
    sortie = {"date": time.strftime("%Y-%m-%d %H:%M"), "modele_base": config.RERANKER_BASE,
              "classement_test": classement_test()}
    meta = config.RERANKER_ADAPTE / "maintidoc_meta.json"
    if meta.exists():
        sortie["entrainement"] = json.loads(meta.read_text(encoding="utf-8"))
    if not args.sans_recherche:
        print("B. Recherche complète sur les 20 questions")
        sortie["recherche_20_questions"] = recherche_20_questions()
    (DONNEES / "resultats.json").write_text(json.dumps(sortie, ensure_ascii=False, indent=2), encoding="utf-8")
    print("-> eval/reranker/resultats.json")


if __name__ == "__main__":
    main()
