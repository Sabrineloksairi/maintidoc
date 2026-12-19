"""Jetons signés (HMAC-SHA256) partagés entre l'application et le serveur MCP.

- jeton d'utilisateur : identifie l'utilisateur de la session MCP (le serveur ne fait pas confiance
  à un nom passé en paramètre) ;
- jeton d'approbation : émis UNIQUEMENT après la validation humaine, il est lié à l'utilisateur, à
  l'équipement et au contenu EXACT du ticket (titre + description). Toute modification du contenu
  invalide le jeton : une nouvelle validation est nécessaire.
Le secret vient de l'environnement (MAINTIDOC_SECRET_MCP, dans .env, jamais dans Git). Sans secret,
toute opération signée est refusée (on échoue en mode fermé).
"""
from __future__ import annotations

import hashlib
import hmac
import os
import time


class JetonInvalide(PermissionError):
    pass


def _secret() -> bytes:
    s = os.getenv("MAINTIDOC_SECRET_MCP", "")
    if len(s) < 16:
        raise JetonInvalide("secret MCP absent ou trop court (MAINTIDOC_SECRET_MCP dans .env)")
    return s.encode()


def _signer(message: str) -> str:
    return hmac.new(_secret(), message.encode(), hashlib.sha256).hexdigest()


def empreinte_contenu(equipment_id: str, title: str, description: str) -> str:
    return hashlib.sha256(f"{equipment_id}\x1f{title}\x1f{description}".encode()).hexdigest()


# --- Jeton d'utilisateur (identité de la session MCP) ------------------------------------------
def emettre_jeton_utilisateur(utilisateur: str, duree_s: int = 900) -> str:
    expiration = int(time.time()) + duree_s
    return f"{utilisateur}.{expiration}.{_signer(f'utilisateur|{utilisateur}|{expiration}')}"


def verifier_jeton_utilisateur(jeton: str) -> str:
    try:
        utilisateur, expiration, signature = jeton.rsplit(".", 2)
    except ValueError as e:
        raise JetonInvalide("jeton d'utilisateur mal formé") from e
    attendu = _signer(f"utilisateur|{utilisateur}|{expiration}")
    if not hmac.compare_digest(signature, attendu):
        raise JetonInvalide("jeton d'utilisateur invalide")
    if int(expiration) < time.time():
        raise JetonInvalide("jeton d'utilisateur expiré")
    return utilisateur


# --- Jeton d'approbation (validation humaine d'un contenu précis) ---------------------------------
def emettre_approbation(utilisateur: str, equipment_id: str, title: str, description: str,
                        duree_s: int = 600) -> str:
    expiration = int(time.time()) + duree_s
    empreinte = empreinte_contenu(equipment_id, title, description)
    return f"{expiration}.{_signer(f'approbation|{utilisateur}|{empreinte}|{expiration}')}"


def verifier_approbation(jeton: str, utilisateur: str, equipment_id: str, title: str, description: str) -> None:
    try:
        expiration, signature = jeton.split(".", 1)
        int(expiration)
    except (ValueError, AttributeError) as e:
        raise JetonInvalide("jeton d'approbation absent ou mal formé") from e
    empreinte = empreinte_contenu(equipment_id, title, description)
    attendu = _signer(f"approbation|{utilisateur}|{empreinte}|{expiration}")
    if not hmac.compare_digest(signature, attendu):
        raise JetonInvalide("approbation invalide : autre utilisateur ou contenu modifié depuis la validation")
    if int(expiration) < time.time():
        raise JetonInvalide("approbation expirée : nouvelle validation nécessaire")
