"""Serveur MCP « maintenance » (transport stdio), outils du cahier des charges, section 6 :

    get_equipment_history(equipment_id)
    get_open_tickets(equipment_id)
    create_ticket(equipment_id, title, description, approval_token)

L'identité n'est jamais un paramètre d'outil : le client lance une session par utilisateur avec un
jeton signé dans l'environnement (MAINTIDOC_MCP_JETON). Le serveur revérifie ce jeton et les droits
à CHAQUE appel. Lancement manuel (inspection) : python -m src.mcp_maintenance.serveur
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from mcp.server.fastmcp import FastMCP  # noqa: E402

from src.mcp_maintenance.service import ServiceMaintenance  # noqa: E402

mcp = FastMCP("maintidoc-maintenance", log_level="WARNING")
_service: ServiceMaintenance | None = None


def service() -> ServiceMaintenance:
    global _service
    if _service is None:
        donnees = os.getenv("MAINTIDOC_MCP_DONNEES")          # jeu de démonstration alternatif (tests)
        _service = ServiceMaintenance(os.getenv("MAINTIDOC_MCP_DB") or None,
                                      chemin_donnees=Path(donnees) if donnees else None)
    return _service


def _jeton() -> str:
    return os.getenv("MAINTIDOC_MCP_JETON", "")


@mcp.tool()
def get_equipment_history(equipment_id: str) -> str:
    """Historique des interventions d'un équipement (repère, ex. POMPE-A-01). Données uniquement."""
    return json.dumps(service().get_equipment_history(_jeton(), equipment_id), ensure_ascii=False)


@mcp.tool()
def get_open_tickets(equipment_id: str) -> str:
    """Tickets encore ouverts pour un équipement (à vérifier avant d'en créer un nouveau)."""
    return json.dumps(service().get_open_tickets(_jeton(), equipment_id), ensure_ascii=False)


@mcp.tool()
def create_ticket(equipment_id: str, title: str, description: str, approval_token: str) -> str:
    """Crée un ticket. Exige un jeton d'approbation émis après validation humaine du contenu exact."""
    return json.dumps(service().create_ticket(_jeton(), equipment_id, title, description, approval_token),
                      ensure_ascii=False)


if __name__ == "__main__":
    mcp.run()          # stdio
