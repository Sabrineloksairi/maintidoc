"""Tableau de surveillance du prototype (cahier des charges, section 11.7) : erreurs, latences,
consommation du modèle et refus d'accès, à partir des journaux de métadonnées (aucun contenu brut).

  data/journal_generation.jsonl : une ligne par réponse (statut, durée, appels au modèle, alertes)
  data/journal_acces.jsonl      : refus d'accès, utilisateurs inconnus, quotas, approbations refusées

Usage : python scripts/surveiller.py [--depuis 2026-12-19]
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src import config  # noqa: E402
from src.surveillance import JOURNAL_ACCES  # noqa: E402


def lire(chemin: Path, depuis: str) -> list[dict]:
    if not chemin.exists():
        return []
    lignes = []
    for l in chemin.read_text(encoding="utf-8").splitlines():
        try:
            e = json.loads(l)
        except ValueError:
            continue
        if e.get("horodatage", "") >= depuis:
            lignes.append(e)
    return lignes


def p95(v: list[float]) -> float:
    v = sorted(v)
    return v[min(len(v) - 1, round(0.95 * (len(v) - 1)))]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--depuis", default="", help="date ISO minimale, ex. 2026-12-19")
    args = ap.parse_args()
    gen = lire(config.JOURNAL_GENERATION, args.depuis)
    acc = lire(JOURNAL_ACCES, args.depuis)

    print(f"== Réponses : {len(gen)}")
    if gen:
        durees = [e["duree_ms"] / 1000 for e in gen if "duree_ms" in e]
        print(f"  latence médiane {statistics.median(durees):.1f} s · p95 {p95(durees):.1f} s · max {max(durees):.1f} s")
        print(f"  appels au modèle : moyenne {statistics.mean(e.get('appels_modele', 0) for e in gen):.2f}, "
              f"total {sum(e.get('appels_modele', 0) for e in gen)}")
        print("  statuts : " + ", ".join(f"{k} {v}" for k, v in Counter(e["statut"] for e in gen).most_common()))
        corriges = sum(1 for e in gen if e.get("statut_modele") and e["statut_modele"] != e["statut"])
        print(f"  statut du modèle corrigé par les contrôles : {corriges}")
        alertes = Counter(a for e in gen for a in e.get("alertes", []))
        print("  alertes de sécurité : " + (", ".join(f"{k} ({v})" for k, v in alertes.items()) or "aucune"))
        print("  par modèle : " + ", ".join(f"{k} {v}" for k, v in Counter(e.get("modele") for e in gen).items()))
        print("  par utilisateur : " + ", ".join(f"{k} {v}" for k, v in Counter(e.get("utilisateur") for e in gen).items()))
    print(f"== Événements d'accès : {len(acc)}")
    for (ev, route), n in Counter((e["evenement"], e.get("route", "")) for e in acc).most_common():
        print(f"  {ev:22} {route:28} {n}")


if __name__ == "__main__":
    main()
