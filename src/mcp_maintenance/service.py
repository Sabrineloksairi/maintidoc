"""Service de maintenance de démonstration (logique métier du serveur MCP).

Stockage : SQLite (data/maintenance_demo.db), initialisé depuis config/maintenance_demo.yaml.
Chaque appel vérifie l'utilisateur (jeton signé) et ses droits sur la famille de l'équipement.
Minimisation : le nom des intervenants n'est renvoyé qu'aux responsables.
create_ticket : jeton d'approbation obligatoire (lié à l'utilisateur et au contenu exact) et clé
d'idempotence (empreinte utilisateur + contenu) qui empêche toute création en double.
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import yaml

from src import config
from src.acces.controle import groupes_de
from src.surveillance import journaliser
from src.mcp_maintenance.securite import (JetonInvalide, empreinte_contenu, verifier_approbation,
                                          verifier_jeton_utilisateur)

LONGUEUR_MAX = {"title": 120, "description": 2000}


class AccesRefuseMCP(PermissionError):
    pass


class ServiceMaintenance:
    def __init__(self, chemin_db: Path | str | None = None, chemin_donnees: Path | None = None):
        self.chemin_db = str(chemin_db or (config.DATA_DIR / "maintenance_demo.db"))
        donnees = yaml.safe_load(open(chemin_donnees or config.RACINE / "config" / "maintenance_demo.yaml",
                                      encoding="utf-8"))
        self.equipements = donnees["equipements"]
        self.acces = donnees["acces"]
        self._initialiser(donnees["interventions"])

    # --- stockage ---------------------------------------------------------------------------
    def _cnx(self) -> sqlite3.Connection:
        Path(self.chemin_db).parent.mkdir(parents=True, exist_ok=True) if self.chemin_db != ":memory:" else None
        cnx = sqlite3.connect(self.chemin_db)
        cnx.row_factory = sqlite3.Row
        return cnx

    def _initialiser(self, interventions: list[dict]) -> None:
        with self._cnx() as cnx:
            cnx.execute("""CREATE TABLE IF NOT EXISTS tickets (
                ticket TEXT PRIMARY KEY, equipement TEXT NOT NULL, date TEXT NOT NULL, code TEXT,
                titre TEXT, description TEXT NOT NULL, statut TEXT NOT NULL, intervenant TEXT,
                cree_par TEXT, cle_idempotence TEXT UNIQUE)""")
            if cnx.execute("SELECT COUNT(*) FROM tickets").fetchone()[0] == 0:
                cnx.executemany(
                    "INSERT INTO tickets (ticket, equipement, date, code, titre, description, statut, intervenant)"
                    " VALUES (:ticket, :equipement, :date, :code, NULL, :description, :statut, :intervenant)",
                    [{**i, "date": str(i["date"])} for i in interventions])

    # --- contrôle d'accès (à chaque appel) -------------------------------------------------------
    def _autoriser(self, jeton_utilisateur: str, equipment_id: str) -> tuple[str, list[str]]:
        try:
            utilisateur = verifier_jeton_utilisateur(jeton_utilisateur)
        except JetonInvalide as e:
            raise AccesRefuseMCP(str(e)) from e
        if equipment_id not in self.equipements:
            raise AccesRefuseMCP(f"équipement inconnu : {equipment_id}")
        groupes = groupes_de(utilisateur)
        autorises = self.acces[self.equipements[equipment_id]["famille"]]
        if not set(groupes) & set(autorises):
            journaliser("acces_refuse", utilisateur, route="mcp", ressource=equipment_id)
            raise AccesRefuseMCP(f"accès refusé à {equipment_id} pour {utilisateur}")
        return utilisateur, groupes

    @staticmethod
    def _ligne(row: sqlite3.Row, responsable: bool) -> dict:
        d = {k: row[k] for k in ("ticket", "date", "code", "description", "statut")}
        if row["titre"]:
            d["titre"] = row["titre"]
        if responsable:
            d["intervenant"] = row["intervenant"]
        return d

    # --- outils -------------------------------------------------------------------------------
    def get_equipment_history(self, jeton_utilisateur: str, equipment_id: str) -> dict:
        _, groupes = self._autoriser(jeton_utilisateur, equipment_id)
        with self._cnx() as cnx:
            rows = cnx.execute("SELECT * FROM tickets WHERE equipement = ? ORDER BY date", (equipment_id,)).fetchall()
        return {"equipment_id": equipment_id, **self.equipements[equipment_id],
                "interventions": [self._ligne(r, "responsables" in groupes) for r in rows]}

    def get_open_tickets(self, jeton_utilisateur: str, equipment_id: str) -> dict:
        _, groupes = self._autoriser(jeton_utilisateur, equipment_id)
        with self._cnx() as cnx:
            rows = cnx.execute("SELECT * FROM tickets WHERE equipement = ? AND statut = 'ouvert' ORDER BY date",
                               (equipment_id,)).fetchall()
        return {"equipment_id": equipment_id, "tickets_ouverts": [self._ligne(r, "responsables" in groupes)
                                                                  for r in rows]}

    def create_ticket(self, jeton_utilisateur: str, equipment_id: str, title: str, description: str,
                      approval_token: str) -> dict:
        utilisateur, _ = self._autoriser(jeton_utilisateur, equipment_id)
        for champ, valeur in (("title", title), ("description", description)):
            if not valeur.strip() or len(valeur) > LONGUEUR_MAX[champ]:
                raise ValueError(f"{champ} vide ou trop long (max {LONGUEUR_MAX[champ]} caractères)")
        try:
            verifier_approbation(approval_token, utilisateur, equipment_id, title, description)
        except JetonInvalide as e:
            journaliser("approbation_refusee", utilisateur, route="mcp/create_ticket", ressource=equipment_id)
            raise AccesRefuseMCP(str(e)) from e
        cle = empreinte_contenu(equipment_id, title, description) + ":" + utilisateur
        with self._cnx() as cnx:
            existant = cnx.execute("SELECT * FROM tickets WHERE cle_idempotence = ?", (cle,)).fetchone()
            if existant:
                return {"ticket": existant["ticket"], "statut": existant["statut"], "doublon": True}
            annee = datetime.now(timezone.utc).year
            n = cnx.execute("SELECT COUNT(*) FROM tickets WHERE ticket LIKE ?", (f"TCK-{annee}-%",)).fetchone()[0]
            numero = f"TCK-{annee}-{9000 + n + 1:04d}"           # plage 9000+ : tickets créés par la démo
            cnx.execute("INSERT INTO tickets (ticket, equipement, date, code, titre, description, statut, "
                        "intervenant, cree_par, cle_idempotence) VALUES (?, ?, ?, NULL, ?, ?, 'ouvert', NULL, ?, ?)",
                        (numero, equipment_id, datetime.now(timezone.utc).date().isoformat(), title,
                         description, utilisateur, cle))
        return {"ticket": numero, "statut": "ouvert", "doublon": False}

    def nombre_tickets_crees(self) -> int:
        with self._cnx() as cnx:
            return cnx.execute("SELECT COUNT(*) FROM tickets WHERE cree_par IS NOT NULL").fetchone()[0]
