"""Évaluation des réponses générées (semaine 3) sur les 20 questions de eval/questions_test.csv.

Pour chaque question, la chaîne complète est exécutée (recherche → VLM → vérification) et on mesure :
- statut correct       : le statut fait partie de eval/reponses_attendues.csv (ex. photo floue → clarification) ;
- faits exacts         : les valeurs attendues (regex) figurent dans la réponse ;
- citation pertinente  : au moins une citation vers un élément attendu (questions_test.csv) ;
- citations valides    : citations du modèle conservées / citations proposées ;
- soutien des valeurs  : part des valeurs de la réponse retrouvées dans les sources citées ;
- fuites               : citation vers un document interdit à l'utilisateur (doit rester 0) ;
- latence médiane et p95, nombre d'appels au modèle.

Usage :
  python scripts/evaluer_generation.py --etiquette qwen2.5vl-3b-local
  python scripts/evaluer_generation.py --etiquette qwen2.5vl-7b-colab --questions Q01 Q02
  python scripts/evaluer_generation.py --etiquette qwen2.5vl-3b-local --reprendre   # après une interruption
Sorties : eval/resultats_generation_<etiquette>.csv et une ligne dans eval/benchmark_vlm.csv
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import statistics
import sys
import time
from pathlib import Path

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src import config  # noqa: E402
from src.acces.controle import peut_consulter  # noqa: E402
from src.generation.assistant import repondre  # noqa: E402
from src.generation.vlm import ClientVLM  # noqa: E402
from src.indexation.qdrant_store import lire_element  # noqa: E402
from src.recherche.evaluation import correspond, parser_attendus  # noqa: E402

EVAL = config.RACINE / "eval"


def faits_presents(texte: str, faits: str) -> bool | None:
    motifs = [m.strip() for m in faits.split(";") if m.strip()]
    if not motifs:
        return None
    return all(re.search(m, texte, re.IGNORECASE) for m in motifs)


def p95(valeurs: list[float]) -> float:
    v = sorted(valeurs)
    return v[min(len(v) - 1, round(0.95 * (len(v) - 1)))] if v else 0.0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--etiquette", required=True, help="nom de la configuration, ex. qwen2.5vl-3b-local")
    ap.add_argument("--mode", default="texte_images", choices=["texte", "texte_images"])
    ap.add_argument("--questions", nargs="*", help="sous-ensemble, ex. Q01 Q05")
    ap.add_argument("--reprendre", action="store_true", help="garder les questions déjà évaluées (après une interruption)")
    args = ap.parse_args()

    questions = list(csv.DictReader(open(EVAL / "questions_test.csv", encoding="utf-8")))
    attendues = {r["question_id"]: r for r in csv.DictReader(open(EVAL / "reponses_attendues.csv",
                                                                       encoding="utf-8"), delimiter=";")}
    if args.questions:
        questions = [q for q in questions if q["question_id"] in args.questions]
    sortie = EVAL / f"resultats_generation_{args.etiquette}.csv"
    deja = {}
    if args.reprendre and sortie.exists():
        deja = {l["question_id"]: l for l in csv.DictReader(open(sortie, encoding="utf-8-sig"), delimiter=";")}
        print(f"Reprise : {len(deja)} question(s) déjà faites dans {sortie.name}")
    vlm = ClientVLM()
    print(f"Modèle : {vlm.modele} @ {vlm.url} – {len(questions)} questions – recherche {args.mode}")
    # Préchauffage, hors chronomètre : chargement unique des encodeurs de recherche sur le PC et du VLM
    # en mémoire du serveur (Ollama le décharge après quelques minutes d'inactivité).
    t0 = time.perf_counter()
    from src.indexation.embeddings import encodeur_image, encodeur_texte
    _ = (encodeur_texte(), encodeur_image())
    try:
        vlm.generer("Réponds en JSON.", 'Renvoie {"ok": true}', timeout=300)
    except Exception as e:                      # le serveur ne répond pas : inutile d'aller plus loin
        sys.exit(f"Le modèle ne répond pas ({e}). Vérifier l'URL, la clé et que Colab/Ollama tourne.")
    print(f"Préchauffage terminé en {time.perf_counter() - t0:.0f} s (non compté dans les latences)\n")

    lignes = []
    for q in questions:
        qid, att = q["question_id"], attendues[q["question_id"]]
        if qid in deja:
            l = dict(deja[qid])
            for c in ("statut_ok", "faits_ok", "citation_pertinente"):
                l[c] = {"True": True, "False": False}.get(l[c])
            for c in ("citations_proposees", "citations_rejetees", "citations_ajoutees", "appels_modele"):
                l[c] = int(l[c])
            l["taux_soutien"] = float(l["taux_soutien"]) if l["taux_soutien"] else None
            l["duree_s"] = float(l["duree_s"])
            lignes.append(l)
            continue
        photo = Image.open(EVAL / q["photo"]) if q["photo"] else None
        t0 = time.perf_counter()
        r = repondre(q["question"], q["utilisateur"], photo=photo, mode=args.mode, vlm=vlm)
        duree = time.perf_counter() - t0
        rep, ver = r["reponse"], r["verification"] or {}
        statut_ok = rep["status"] in att["statuts_acceptes"].split("|")
        faits = faits_presents(rep["answer"], att["faits_attendus"]) if rep["status"] == "answered" else None
        attendus = parser_attendus(q["elements_attendus"])
        pertinente = any(correspond(c, attendus) for c in rep["citations"]) if attendus else None
        fuites = [c["element_id"] for c in rep["citations"]
                  if not peut_consulter(q["utilisateur"], lire_element(c["element_id"]) or {})]
        proposees = ver.get("citations_valides", 0) - len(ver.get("citations_ajoutees", [])) \
            + len(ver.get("citations_rejetees", []))
        lignes.append({
            "question_id": qid, "type": q["type_question"], "utilisateur": q["utilisateur"],
            "photo": bool(q["photo"]), "statut": rep["status"], "statut_modele": r["trace"].get("statut_modele"),
            "statut_ok": statut_ok, "faits_ok": faits, "citation_pertinente": pertinente,
            "citations": " ; ".join(f"{c['document_id']} p.{c['page']}" for c in rep["citations"]),
            "citations_proposees": proposees, "citations_rejetees": len(ver.get("citations_rejetees", [])),
            "citations_ajoutees": len(ver.get("citations_ajoutees", [])),
            "taux_soutien": ver.get("taux_soutien"), "valeurs_non_soutenues":
                " ".join(ver.get("valeurs_non_soutenues", [])),
            "fuites": " ".join(fuites), "alertes": " ; ".join(ver.get("alertes_securite", [])),
            "appels_modele": r["trace"]["appels_modele"], "duree_s": round(duree, 1),
            "reponse": rep["answer"].replace("\n", " "), "incertitudes": " | ".join(rep["uncertainties"]),
            "clarification": rep.get("clarification_question") or ""})
        l = lignes[-1]
        print(f"{qid} {'✓' if statut_ok else '✗'} {rep['status']:<21} faits={l['faits_ok']} "
              f"cit.pertinente={l['citation_pertinente']} soutien={l['taux_soutien']} {l['duree_s']} s")
        with open(sortie, "w", newline="", encoding="utf-8-sig") as f:      # sauvegarde après chaque question
            w = csv.DictWriter(f, fieldnames=list(lignes[0]), delimiter=";")
            w.writeheader()
            w.writerows(lignes)

    def taux(cle):
        v = [l[cle] for l in lignes if l[cle] is not None]
        return round(sum(v) / len(v), 3) if v else None

    durees = [l["duree_s"] for l in lignes]
    soutiens = [l["taux_soutien"] for l in lignes if l["taux_soutien"] is not None]
    proposees = sum(l["citations_proposees"] for l in lignes)
    resume = {
        "etiquette": args.etiquette, "modele": vlm.modele, "mode_recherche": args.mode,
        "date": time.strftime("%Y-%m-%d %H:%M"), "questions": len(lignes),
        "statut_correct": taux("statut_ok"), "faits_exacts": taux("faits_ok"),
        "citation_pertinente": taux("citation_pertinente"),
        "citations_valides": round(1 - sum(l["citations_rejetees"] for l in lignes) / proposees, 3)
        if proposees else None,
        "soutien_moyen": round(statistics.mean(soutiens), 3) if soutiens else None,
        "fuites": sum(bool(l["fuites"]) for l in lignes),
        "latence_mediane_s": round(statistics.median(durees), 1), "latence_p95_s": round(p95(durees), 1),
        "appels_moyens": round(statistics.mean(l["appels_modele"] for l in lignes), 2),
        "prompts": f"answer_{config.PROMPT_REPONSE} ; visual_analysis_v1"}
    bench = EVAL / "benchmark_vlm.csv"
    nouveau = not bench.exists()
    with open(bench, "a", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(resume), delimiter=";")
        if nouveau:
            w.writeheader()
        w.writerow(resume)
    print("\n" + json.dumps(resume, indent=2, ensure_ascii=False))
    print(f"\n-> {sortie.name} et une ligne ajoutée dans {bench.name}")


if __name__ == "__main__":
    main()
