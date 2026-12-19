"""Client MCP de l'agent : lance le serveur maintenance en stdio pour UNE session utilisateur.

- le jeton d'utilisateur signé est passé au serveur dans son environnement (jamais au modèle) ;
- budget : au plus MAX_APPELS_MCP appels par demande (cahier des charges : 3) ;
- les résultats d'outils sont renvoyés comme données JSON ; une erreur d'outil (accès refusé,
  approbation invalide) devient une exception ErreurMCP.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from src import config
from src.mcp_maintenance.securite import emettre_jeton_utilisateur

MAX_APPELS_MCP = int(os.getenv("MAINTIDOC_MAX_APPELS_MCP", "3"))


def _executer(fabrique):
    """Exécute une coroutine depuis du code synchrone, même si une boucle asyncio tourne déjà
    (FastAPI, Streamlit) : dans ce cas, on l'exécute dans un fil séparé."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(fabrique())
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(lambda: asyncio.run(fabrique())).result()


class ErreurMCP(RuntimeError):
    pass


class BudgetMCPDepasse(ErreurMCP):
    pass


@dataclass
class ClientMaintenance:
    utilisateur: str
    appels: list = field(default_factory=list)          # journal : outil, équipement, succès

    def _parametres(self) -> StdioServerParameters:
        env = {k: v for k, v in os.environ.items()}
        env["MAINTIDOC_MCP_JETON"] = emettre_jeton_utilisateur(self.utilisateur)
        env["PYTHONPATH"] = str(config.RACINE)
        env["PYTHONWARNINGS"] = "ignore"
        return StdioServerParameters(command=sys.executable, args=["-m", "src.mcp_maintenance.serveur"],
                                     env=env, cwd=str(config.RACINE))

    async def _appeler(self, demandes: list[tuple[str, dict]]) -> tuple[list[dict], str | None]:
        resultats, erreur = [], None
        async with stdio_client(self._parametres()) as (lecture, ecriture):
            async with ClientSession(lecture, ecriture) as session:
                await session.initialize()
                for outil, arguments in demandes:
                    r = await session.call_tool(outil, arguments)
                    texte = "".join(getattr(c, "text", "") for c in r.content)
                    self.appels.append({"outil": outil, "equipment_id": arguments.get("equipment_id"),
                                        "ok": not r.isError})
                    if r.isError:                       # on sort proprement de la session avant de lever
                        erreur = texte or f"erreur de l'outil {outil}"
                        break
                    resultats.append(json.loads(texte))
        return resultats, erreur

    def appeler(self, *demandes: tuple[str, dict]) -> list[dict]:
        if len(self.appels) + len(demandes) > MAX_APPELS_MCP:
            raise BudgetMCPDepasse(f"plus de {MAX_APPELS_MCP} appels MCP pour cette demande")
        resultats, erreur = _executer(lambda: self._appeler(list(demandes)))
        if erreur:
            raise ErreurMCP(erreur.replace("Error executing tool ", ""))
        return resultats

    def outils_disponibles(self) -> list[str]:
        async def lister():
            async with stdio_client(self._parametres()) as (lecture, ecriture):
                async with ClientSession(lecture, ecriture) as session:
                    await session.initialize()
                    return [t.name for t in (await session.list_tools()).tools]
        return _executer(lister)
