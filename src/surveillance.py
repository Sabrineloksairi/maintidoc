"""Surveillance et quotas (semaine 6, cahier des charges sections 9 et 11).

- journal des événements d'accès (data/journal_acces.jsonl) : refus, quotas dépassés, erreurs ;
  métadonnées seulement (utilisateur, type, ressource, horodatage), jamais de contenu brut ;
- quota par utilisateur : au plus MAINTIDOC_QUOTA_HEURE demandes coûteuses (recherche, réponse,
  agent) sur une heure glissante ; au-delà, l'API répond 429.
Le journal des réponses (data/journal_generation.jsonl) est écrit par src/generation/assistant.py.
"""
from __future__ import annotations

import json
import os
import threading
import time
from collections import defaultdict, deque
from datetime import datetime, timezone

from src import config

JOURNAL_ACCES = config.DATA_DIR / "journal_acces.jsonl"
QUOTA_HEURE = int(os.getenv("MAINTIDOC_QUOTA_HEURE", "30"))


def journaliser(evenement: str, utilisateur: str | None, **meta) -> None:
    """evenement : acces_refuse | utilisateur_inconnu | quota_depasse | erreur | approbation_refusee…"""
    entree = {"horodatage": datetime.now(timezone.utc).isoformat(timespec="seconds"), "evenement": evenement,
              "utilisateur": utilisateur, **{k: v for k, v in meta.items() if v is not None}}
    try:
        JOURNAL_ACCES.parent.mkdir(parents=True, exist_ok=True)
        with open(JOURNAL_ACCES, "a", encoding="utf-8") as f:
            f.write(json.dumps(entree, ensure_ascii=False) + "\n")
    except OSError:
        pass


class Quota:
    def __init__(self, maximum: int = QUOTA_HEURE, fenetre_s: int = 3600):
        self.maximum, self.fenetre = maximum, fenetre_s
        self._appels: dict[str, deque] = defaultdict(deque)
        self._verrou = threading.Lock()

    def consommer(self, utilisateur: str) -> bool:
        """True si la demande est acceptée (et comptée), False si le quota est atteint."""
        maintenant = time.monotonic()
        with self._verrou:
            file = self._appels[utilisateur]
            while file and maintenant - file[0] > self.fenetre:
                file.popleft()
            if len(file) >= self.maximum:
                return False
            file.append(maintenant)
            return True

    def reinitialiser(self) -> None:
        with self._verrou:
            self._appels.clear()


quota = Quota()
