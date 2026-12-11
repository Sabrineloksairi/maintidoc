"""Prompts versionnés (dossier prompts/, suivis dans Git).

Chaque fichier YAML contient : id, version, description, system, user.
Les champs {nom} du gabarit « user » sont remplacés par simple substitution (les accolades du JSON
d'exemple dans « system » ne sont donc jamais interprétées).
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache

import yaml

from src import config


@dataclass(frozen=True)
class Prompt:
    id: str
    version: str
    system: str
    user: str

    @property
    def reference(self) -> str:
        return f"{self.id}_{self.version}"

    def remplir(self, **valeurs) -> str:
        texte = self.user
        for cle, val in valeurs.items():
            texte = texte.replace("{" + cle + "}", str(val))
        return texte


@lru_cache(maxsize=None)
def charger(nom: str, version: str = "v1") -> Prompt:
    chemin = config.PROMPTS_DIR / f"{nom}_{version}.yaml"
    with open(chemin, encoding="utf-8") as f:
        d = yaml.safe_load(f)
    return Prompt(id=d["id"], version=d["version"], system=d["system"], user=d["user"])
