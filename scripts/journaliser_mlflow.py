"""Enregistre dans MLflow toutes les expériences mesurées du projet (cahier des charges, section 11.5).

Une « run » par configuration évaluée, avec paramètres, métriques, fichier de résultats en artefact et
le commit Git correspondant :
  L2  recherche  : texte seul / texte+images / RRF égal          (eval/metriques.json)
  S3  VLM        : 3B local / 7B Colab, prompts v1-v2, garde-fous (eval/benchmark_vlm.csv)
  S5  reranker   : aucun / origine / adapté, test et 20 questions (eval/reranker/resultats.json)
  S2  benchmarks : OCR et encodeurs texte-image                   (eval/benchmark_outils.csv)
Relancer le script ne duplique rien (chaque run porte une clé = fichier source + empreinte + configuration).

Usage :   python scripts/journaliser_mlflow.py
Interface : mlflow ui --backend-store-uri ./mlruns   puis http://127.0.0.1:5000
"""
from __future__ import annotations

import csv
import hashlib
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src import config  # noqa: E402

EVAL = config.RACINE / "eval"


def _git() -> str:
    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=config.RACINE, capture_output=True,
                              text=True, timeout=10).stdout.strip() or "inconnu"
    except (OSError, subprocess.SubprocessError):
        return "inconnu"


def _empreinte(chemin: Path) -> str:
    return hashlib.sha256(chemin.read_bytes()).hexdigest()[:12]


def _nombre(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


class Journal:
    def __init__(self, mlflow, experience: str = "maintidoc"):
        self.mlflow = mlflow
        mlflow.set_experiment(experience)
        self.commit = _git()
        self.crees = self.ignores = 0

    def run(self, nom: str, source: Path, params: dict, metriques: dict, phase: str):
        cle = f"{source.relative_to(config.RACINE).as_posix()}:{_empreinte(source)}:{nom}"
        deja = self.mlflow.search_runs(filter_string=f"tags.cle = '{cle}'", output_format="list")
        if deja:
            self.ignores += 1
            return
        with self.mlflow.start_run(run_name=nom):
            self.mlflow.set_tags({"cle": cle, "phase": phase, "commit_git": self.commit,
                                  "source": source.relative_to(config.RACINE).as_posix()})
            self.mlflow.log_params({k: str(v)[:250] for k, v in params.items() if v not in (None, "")})
            self.mlflow.log_metrics({k.replace("@", "_at_"): v for k, v in metriques.items()
                                     if isinstance(v, (int, float)) and v is not None})
            self.mlflow.log_artifact(str(source))
        self.crees += 1


def main():
    import mlflow
    mlflow.set_tracking_uri((config.RACINE / "mlruns").as_uri())
    j = Journal(mlflow)

    # L2 — recherche multimodale
    source = EVAL / "metriques.json"
    if source.exists():
        m = json.loads(source.read_text(encoding="utf-8"))
        for variante in ("texte", "texte_images", "texte_images_rrf_egal"):
            if variante in m:
                v = m[variante]
                j.run(f"L2-recherche-{variante}", source,
                      {"variante": variante, "encodeur_texte": m.get("encodeur_texte"),
                       "encodeur_image": m.get("encodeur_image"), "questions": m.get("nb_questions_pertinence")},
                      {"recall@5": v.get("recall@5"), "mrr@10": v.get("mrr@10"),
                       "latence_mediane_s": v.get("latence_mediane_s")}, "L2")

    # S3 — modèle vision-langage, prompts et garde-fous
    source = EVAL / "benchmark_vlm.csv"
    if source.exists():
        for r in csv.DictReader(open(source, encoding="utf-8-sig"), delimiter=";"):
            j.run(f"S3-vlm-{r['etiquette']}", source,
                  {"modele": r["modele"], "prompts": r["prompts"], "mode_recherche": r["mode_recherche"],
                   "questions": r["questions"], "date_mesure": r["date"]},
                  {k: _nombre(r[k]) for k in ("statut_correct", "faits_exacts", "citation_pertinente",
                                              "citations_valides", "soutien_moyen", "fuites", "latence_mediane_s",
                                              "latence_p95_s", "appels_moyens")}, "S3")

    # S5 — reranker
    source = EVAL / "reranker" / "resultats.json"
    if source.exists():
        res = json.loads(source.read_text(encoding="utf-8"))
        ent = res.get("entrainement", {})
        for nom in ("aucun", "origine", "adapte"):
            params = {"reranker": nom, "modele_base": res.get("modele_base") if nom != "aucun" else "BGE-M3 seul"}
            if nom == "adapte":
                params.update({k: ent.get(k) for k in ("paires_entrainement", "epoques", "lot", "lr", "graine",
                                                       "donnees_train_sha256", "duree_entrainement_min")})
            met = {}
            for k, v in res.get("classement_test", {}).get(nom, {}).items():
                met[f"test_{k}"] = v
            for k, v in res.get("recherche_20_questions", {}).get(nom, {}).items():
                met[f"q20_{k}"] = v
            j.run(f"S5-reranker-{nom}", source, params, met, "S5")

    # S2 — benchmarks d'outils (OCR, encodeur texte-image)
    source = EVAL / "benchmark_outils.csv"
    if source.exists():
        for r in csv.DictReader(open(source, encoding="utf-8-sig")):
            j.run(f"S2-benchmark-{r['composant']}-{r['option']}", source,
                  {"composant": r["composant"], "option": r["option"], "version": r["version"],
                   "licence": r["licence"], "decision": r["decision"], "qualite": r["qualite"]}, {}, "S2")

    print(f"MLflow : {j.crees} run(s) enregistrée(s), {j.ignores} déjà présente(s) — commit {j.commit}")
    print("Interface : mlflow ui --backend-store-uri ./mlruns   puis http://127.0.0.1:5000")


if __name__ == "__main__":
    main()
