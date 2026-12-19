"""Fine-tuning ciblé du reranker (semaine 5) sur eval/reranker/train.jsonl — CPU, environ 10 minutes.

Modèle de base : MAINTIDOC_RERANKER_BASE (cross-encoder/mmarco-mMiniLMv2-L12-H384-v1, multilingue,
118 M de paramètres). Chaque triplet donne deux paires : (question, passage pertinent) -> 1 et
(question, négatif difficile) -> 0 ; perte BCE (sentence-transformers CrossEncoder.fit).
Le modèle VLM n'est pas modifié.

Usage :
  python scripts/entrainer_reranker.py            # entraînement complet
  python scripts/entrainer_reranker.py --essai    # vérification rapide (60 paires, 1 époque)
Sorties : models/reranker_adapte/ (hors Git) et eval/reranker/entrainement.json (paramètres, durées,
empreinte des données, MRR@10 / nDCG@5 de validation avant et après).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import random
import sys
import time
from importlib.metadata import version
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src import config  # noqa: E402

DONNEES = config.RACINE / "eval" / "reranker"


def charger(split: str) -> list[dict]:
    return [json.loads(l) for l in open(DONNEES / f"{split}.jsonl", encoding="utf-8")]


def paires(triplets: list[dict]) -> list[tuple[str, str, float]]:
    vus, out = set(), []
    for t in triplets:
        for texte, label in ((t["positif_texte"], 1.0), (t["negatif_texte"], 0.0)):
            cle = (t["question"], texte)
            if cle not in vus:
                vus.add(cle)
                out.append((t["question"], texte, label))
    return out


def evaluer(modele, triplets: list[dict]) -> dict:
    """Par question : classe ses passages pertinents et négatifs ; MRR@10 et nDCG@5 moyens."""
    groupes: dict[str, dict] = {}
    for t in triplets:
        g = groupes.setdefault(t["question"], {"pos": {}, "neg": {}})
        g["pos"][t["positif_id"]] = t["positif_texte"]
        g["neg"][t["negatif_id"]] = t["negatif_texte"]
    mrr = ndcg = 0.0
    for q, g in groupes.items():
        cands = [(i, x, True) for i, x in g["pos"].items()] + [(i, x, False) for i, x in g["neg"].items()
                                                                if i not in g["pos"]]
        scores = modele.predict([(q, x) for _, x, _ in cands], batch_size=16, show_progress_bar=False)
        ordre = [cands[i][2] for i in sorted(range(len(cands)), key=lambda i: -scores[i])]
        rang = next((i for i, ok in enumerate(ordre, 1) if ok), None)
        mrr += 1 / rang if rang and rang <= 10 else 0
        dcg = sum(1 / math.log2(i + 1) for i, ok in enumerate(ordre[:5], 1) if ok)
        idcg = sum(1 / math.log2(i + 1) for i in range(1, min(len(g["pos"]), 5) + 1))
        ndcg += dcg / idcg
    n = len(groupes)
    return {"questions": n, "mrr@10": round(mrr / n, 4), "ndcg@5": round(ndcg / n, 4)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--essai", action="store_true", help="60 paires, 1 époque (vérifier que tout marche)")
    ap.add_argument("--epoques", type=int, default=2)
    ap.add_argument("--lot", type=int, default=16)
    ap.add_argument("--lr", type=float, default=2e-5)
    ap.add_argument("--graine", type=int, default=2026)
    args = ap.parse_args()

    import numpy as np
    import torch
    from sentence_transformers import CrossEncoder, InputExample
    from torch.utils.data import DataLoader

    random.seed(args.graine)
    np.random.seed(args.graine)
    torch.manual_seed(args.graine)
    torch.set_num_threads(max(1, torch.get_num_threads()))

    train, val = charger("train"), charger("val")
    donnees = paires(train)
    random.shuffle(donnees)
    if args.essai:
        donnees, args.epoques, val = donnees[:60], 1, val[:20]
    print(f"Base : {config.RERANKER_BASE} — {len(donnees)} paires d'entraînement, {len(val)} triplets de validation")

    t0 = time.perf_counter()
    modele = CrossEncoder(config.RERANKER_BASE, num_labels=1, max_length=config.RERANKER_LONGUEUR, device="cpu")
    print(f"Modèle chargé en {time.perf_counter() - t0:.0f} s")
    avant = evaluer(modele, val)
    print(f"Validation AVANT : {avant}")

    chargeur = DataLoader([InputExample(texts=[q, p], label=y) for q, p, y in donnees], shuffle=True,
                          batch_size=args.lot)
    etapes = len(chargeur) * args.epoques
    t1 = time.perf_counter()
    modele.fit(train_dataloader=chargeur, epochs=args.epoques, warmup_steps=max(1, etapes // 10),
               optimizer_params={"lr": args.lr}, show_progress_bar=True)
    duree = time.perf_counter() - t1
    apres = evaluer(modele, val)
    print(f"Validation APRÈS : {apres}  (entraînement {duree / 60:.1f} min)")

    sortie = config.RERANKER_ADAPTE if not args.essai else config.RERANKER_ADAPTE.with_name("reranker_essai")
    sortie.mkdir(parents=True, exist_ok=True)
    modele.save(str(sortie))
    meta = {
        "date": time.strftime("%Y-%m-%d %H:%M"), "essai": args.essai, "modele_base": config.RERANKER_BASE,
        "sortie": str(sortie.relative_to(config.RACINE)),
        "donnees_train_sha256": hashlib.sha256((DONNEES / "train.jsonl").read_bytes()).hexdigest()[:16],
        "paires_entrainement": len(donnees), "epoques": args.epoques, "lot": args.lot, "lr": args.lr,
        "etapes": etapes, "longueur_max": config.RERANKER_LONGUEUR, "graine": args.graine,
        "duree_entrainement_min": round(duree / 60, 2), "validation_avant": avant, "validation_apres": apres,
        "versions": {"sentence-transformers": version("sentence-transformers"), "torch": version("torch"),
                     "transformers": version("transformers")}}
    (sortie / "maintidoc_meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    if not args.essai:
        (DONNEES / "entrainement.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"-> modèle enregistré dans {sortie}")


if __name__ == "__main__":
    main()
