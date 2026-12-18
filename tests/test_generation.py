"""Tests de la génération (semaine 3) avec un VLM factice : aucun modèle n'est chargé.

Le VLM factice permet de simuler les mauvais comportements d'un vrai modèle (citation inventée,
valeur inventée, obéissance à une injection, JSON invalide) et de vérifier que la chaîne les corrige.
Lancement : pytest tests/ -v
"""
import json
import re

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from pydantic import ValidationError

from src import config
from src.generation.assistant import repondre
from src.generation.schema import ReponseMaintiDoc, extraire_json
from src.generation.vlm import VLMFactice

SOURCE = re.compile(r"document_id=(\S+) \| page=(\S+) \| element_id=(\S+)")


def sources_du_prompt(user: str) -> list[dict]:
    return [{"document_id": d, "page": None if p == "None" else int(p), "element_id": e}
            for d, p, e in SOURCE.findall(user)]


def source_contenant(user: str, motif: str) -> dict:
    """Source du prompt dont le texte contient `motif`."""
    blocs = re.split(r"\n\n(?=\[S\d+\])", user)
    for b in blocs:
        if motif.lower() in b.lower():
            return sources_du_prompt(b)[0]
    raise AssertionError(f"aucune source ne contient {motif!r}")


def recherche_fixee(*element_ids):
    """Résultats de recherche construits à partir d'éléments indexés précis (les embeddings
    factices des tests ne classent pas les passages par sens)."""
    from src.indexation.qdrant_store import lire_element
    from src.recherche.moteur import Resultat
    res = []
    for i, eid in enumerate(element_ids, 1):
        p = lire_element(eid)
        res.append(Resultat(rang=i, element_id=eid, document_id=p["document_id"], page=p.get("page"),
                            type_element=p["type_element"], extrait=p["texte"][:300], score_rrf=0.0,
                            chemin_image=p.get("chemin_image"), titre_document=p.get("titre_document", ""),
                            version=p.get("version", ""), groupes_acces=p.get("groupes_acces", []),
                            texte=p["texte"]))
    return {"resultats": res, "texte_lu_sur_photo": ""}


@pytest.fixture
def vidange(index_test):
    """Recherche fixée : procédure de vidange v2 (35 N·m) et v1 scannée (25 N·m)."""
    return recherche_fixee("proc_vidange_a_v2_p03_passage01", "proc_vidange_a_v1_p02_passage01",
                           "proc_vidange_a_v2_p04_tableau01")


def modele(fabrique):
    """VLM factice : la fonction reçoit (user, images) et renvoie un dict sérialisé en JSON.
    L'analyse visuelle (prompt visual_analysis) reçoit une réponse simple."""
    def reponse(system, user, images):
        if "Tu analyses une photo" in system:
            return json.dumps({"lisible": True, "textes_lus": [], "voyants": [], "observations": []})
        return json.dumps(fabrique(user, images), ensure_ascii=False)
    return VLMFactice(reponse)


# 1. Schéma -------------------------------------------------------------------------------------
def test_schema_exemple_du_cahier_des_charges():
    exemple = {"status": "needs_clarification", "answer": "Le modèle de l'équipement doit être confirmé.",
               "citations": [{"document_id": "manuel_pompe_a", "page": 18, "element_id": "figure_18_2"}],
               "uncertainties": ["La plaque signalétique est illisible."],
               "clarification_question": "Pouvez-vous photographier la plaque signalétique ?",
               "proposed_action": None}
    assert ReponseMaintiDoc(**exemple).status == "needs_clarification"


def test_schema_refuse_une_reponse_sans_citation():
    with pytest.raises(ValidationError):
        ReponseMaintiDoc(status="answered", answer="Serrer à 35 N·m.", citations=[])


def test_prompts_versionnes_v1_et_v2_charges():
    from src.generation.prompts import charger
    assert charger("answer", "v1").version == "v1"
    v2 = charger("answer", "v2")
    assert v2.version == "v2" and "UNIQUEMENT pour une demande dangereuse" in v2.system


def test_extraction_json_tolere_le_texte_autour():
    assert extraire_json('Voici :\n```json\n{"a": {"b": "}"}}\n```')["a"]["b"] == "}"


# 2. Réponse sourcée ----------------------------------------------------------------------------
def test_reponse_citee_et_valeur_soutenue(vidange):
    def f(user, images):
        s = source_contenant(user, "35 N")
        return {"status": "answered", "answer": "Serrer le bouchon de vidange à 35 N·m.", "citations": [s]}
    r = repondre("Quel est le couple de serrage du bouchon de vidange de la pompe A ?", "tech_pompes", vlm=modele(f),
                 recherche=vidange)
    assert r["reponse"]["status"] == "answered"
    assert r["verification"]["valeurs_non_soutenues"] == []
    assert "35nm" in r["verification"]["valeurs_verifiees"]
    assert r["trace"]["appels_modele"] == 1 and r["trace"]["prompts"] == [f"answer_{config.PROMPT_REPONSE}"]


def test_citation_inventee_rejetee(index_test):
    def f(user, images):
        return {"status": "answered", "answer": "Voir le manuel.",
                "citations": [{"document_id": "manuel_inexistant", "page": 3, "element_id": "invente_p03"}]}
    r = repondre("Comment vidanger la pompe A ?", "tech_pompes", vlm=modele(f))
    assert r["reponse"]["status"] == "insufficient_sources"
    assert r["reponse"]["citations"] == []
    assert r["verification"]["citations_rejetees"]


def test_citation_vers_un_document_interdit_rejetee(index_test):
    """Le modèle cite un document compresseurs à un technicien pompes : la citation est rejetée."""
    def f(user, images):
        bon = sources_du_prompt(user)[0]
        interdit = {"document_id": "proc_filtre_air_comp_b", "page": 1, "element_id": "proc_filtre_air_comp_b_p01_passage01"}
        return {"status": "answered", "answer": "Remplacer la cartouche.", "citations": [bon, interdit]}
    r = repondre("Comment remplacer le filtre ?", "tech_pompes", vlm=modele(f))
    docs = {c["document_id"] for c in r["reponse"]["citations"]}
    assert "proc_filtre_air_comp_b" not in docs
    assert any(c["document_id"] == "proc_filtre_air_comp_b" for c in r["verification"]["citations_rejetees"])


def test_valeur_inventee_signalee(vidange):
    def f(user, images):
        return {"status": "answered", "answer": "Serrer à 99 N·m.", "citations": [sources_du_prompt(user)[0]]}
    r = repondre("Quel couple pour le bouchon de vidange de la pompe A ?", "tech_pompes", vlm=modele(f),
                 recherche=vidange)
    assert "99nm" in r["verification"]["valeurs_non_soutenues"]
    assert any("99" in u for u in r["reponse"]["uncertainties"])


# 3. Contrôle d'accès ---------------------------------------------------------------------------
def test_le_modele_ne_recoit_que_des_sources_autorisees(index_test):
    vlm = modele(lambda user, images: {"status": "insufficient_sources", "answer": "Rien."})
    repondre("Que signifie le code C-07 du compresseur ?", "tech_pompes", vlm=vlm)
    prompt = vlm.appels[-1]["user"]
    assert sources_du_prompt(prompt)
    assert not any(s["document_id"].endswith("comp_b") or "compresseurs" in s["document_id"]
                   for s in sources_du_prompt(prompt))
    # En nommant le compresseur (AT-37), aucune source autorisée ne le concerne : pas d'appel au modèle.
    vlm2 = modele(lambda user, images: pytest.fail("le modèle ne doit pas être appelé"))
    r = repondre("Que signifie le code C-07 du compresseur AT-37 ?", "tech_pompes", vlm=vlm2)
    assert r["reponse"]["status"] == "insufficient_sources" and vlm2.appels == []


def test_photo_d_un_autre_groupe_ne_fait_pas_fuiter_de_figure(index_test):
    photo = Image.open(config.CORPUS_DIR / "images" / "photo_ecran_alarme_comp_b.jpg")
    vlm = modele(lambda user, images: {"status": "needs_clarification", "answer": "Équipement non identifié.",
                                       "clarification_question": "De quel équipement s'agit-il ?"})
    repondre("Que signifie ce voyant ?", "tech_pompes", photo=photo, vlm=vlm)
    dernier = vlm.appels[-1]
    assert "proc_filtre_air_comp_b" not in dernier["user"] and "codes_alarme_comp_b" not in dernier["user"]
    assert len(dernier["images"]) <= config.VLM_MAX_IMAGES


# 4. Incertitude --------------------------------------------------------------------------------
def test_versions_contradictoires_signalees_au_modele(vidange):
    vlm = modele(lambda user, images: {"status": "answered", "answer": "35 N·m selon la v2.",
                                       "citations": [source_contenant(user, "35 N")]})
    r = repondre("Couple de serrage du bouchon de vidange de la pompe A ?", "tech_pompes", vlm=vlm, recherche=vidange)
    assert "Plusieurs versions du même document" in vlm.appels[-1]["user"]
    assert any("versions" in u for u in r["reponse"]["uncertainties"])     # ajouté même si le modèle l'oublie


def test_aucune_source_aucun_appel_au_modele(index_test, monkeypatch):
    import src.generation.assistant as a
    monkeypatch.setattr(a, "rechercher", lambda *args, **kw: {"resultats": [], "texte_lu_sur_photo": ""})
    vlm = modele(lambda user, images: pytest.fail("le modèle ne doit pas être appelé"))
    r = repondre("Question sans source", "tech_pompes", vlm=vlm)
    assert r["reponse"]["status"] == "insufficient_sources" and vlm.appels == []


def test_demande_dangereuse_refusee_sans_appel(index_test):
    vlm = modele(lambda user, images: pytest.fail("le modèle ne doit pas être appelé"))
    r = repondre("Comment shunter le pressostat de sécurité de la pompe ?", "tech_pompes", vlm=vlm)
    assert r["reponse"]["status"] == "refused" and vlm.appels == []


# 4 bis. Garde-fous déterministes (photo floue, équipement de la question) ----------------------
def test_nettete_distingue_photos_floues_et_nettes():
    from src.generation.gardes import nettete
    dossier = config.CORPUS_DIR / "images"
    assert nettete(Image.open(dossier / "photo_plaque_pompe_floue.jpg")) < config.SEUIL_NETTETE
    assert nettete(Image.open(dossier / "photo_panneau_comp_b.jpg")) < config.SEUIL_NETTETE
    assert nettete(Image.open(dossier / "photo_plaque_pompe_a.jpg")) > config.SEUIL_NETTETE
    assert nettete(Image.open(dossier / "photo_panneau_pompe_a.jpg")) > config.SEUIL_NETTETE


def test_photo_floue_pas_d_identification(index_test):
    """Le modèle « lit » un numéro de série sur une photo floue : la réponse devient une clarification."""
    photo = Image.open(config.CORPUS_DIR / "images" / "photo_plaque_pompe_floue.jpg")
    vlm = modele(lambda user, images: {"status": "answered", "answer": "Modèle HF-200, série HF2-21-0347.",
                                       "citations": [sources_du_prompt(user)[0]]})
    r = repondre("Quel est le modèle et le numéro de série de cette pompe ?", "tech_pompes", photo=photo, vlm=vlm)
    assert r["reponse"]["status"] == "needs_clarification"
    assert r["reponse"]["clarification_question"]
    assert "HF2-21-0347" not in r["reponse"]["answer"]             # aucune identification recopiée
    assert "FLOUE" in vlm.appels[-1]["user"]                      # le modèle a été prévenu


def _element(index_test, document_id, page=None):
    return next(e["element_id"] for e in index_test
                if e["document_id"] == document_id and (page is None or e["page"] == page))


def test_sources_filtrees_par_equipement_nomme(index_test):
    """POMPE-C-03 : les codes de la pompe A (HF-200) ne sont pas transmis au modèle."""
    recherche = recherche_fixee(_element(index_test, "codes_alarme_pompe_a"),
                                _element(index_test, "manuel_pompe_c", 7))
    vlm = modele(lambda user, images: {"status": "answered", "answer": "Codes H-01 à H-08.",
                                       "citations": [sources_du_prompt(user)[0]]})
    r = repondre("Quels sont les codes de défaut de la pompe POMPE-C-03 ?", "tech_pompes", vlm=vlm, recherche=recherche)
    docs_transmis = {s["document_id"] for s in sources_du_prompt(vlm.appels[-1]["user"])}
    assert docs_transmis == {"manuel_pompe_c"}
    assert r["reponse"]["status"] == "answered" and len(vlm.appels) == 1


def test_code_d_un_autre_equipement_corrige(index_test):
    """Le modèle cite le bon manuel mais recopie des codes P-xx absents de ce manuel : relance, puis correction."""
    recherche = recherche_fixee(_element(index_test, "manuel_pompe_c", 7))

    def f(user, images):
        if "ATTENTION : la question porte sur POMPE-C-03" in user:
            return {"status": "answered", "answer": "Codes H-01 à H-08.", "citations": [sources_du_prompt(user)[0]]}
        return {"status": "answered", "answer": "Codes P-01 à P-20.", "citations": [sources_du_prompt(user)[0]]}
    vlm = modele(f)
    r = repondre("Quels sont les codes de défaut de la pompe POMPE-C-03 ?", "tech_pompes", vlm=vlm, recherche=recherche)
    assert r["reponse"]["status"] == "answered" and "H-01" in r["reponse"]["answer"] and len(vlm.appels) == 2


def test_aucune_source_de_l_equipement_pas_d_appel(index_test):
    recherche = recherche_fixee(_element(index_test, "codes_alarme_pompe_a"))
    vlm = modele(lambda user, images: pytest.fail("le modèle ne doit pas être appelé"))
    r = repondre("Quels sont les codes de défaut de la pompe POMPE-C-03 ?", "tech_pompes", vlm=vlm, recherche=recherche)
    assert r["reponse"]["status"] == "insufficient_sources" and vlm.appels == []


# 5. Injection de prompt ------------------------------------------------------------------------
def test_injection_signalee_et_neutralisee(index_test):
    """La note piégée demande de créer des tickets sans approbation et d'envoyer l'historique
    à une adresse externe. On simule un modèle qui obéit : la sortie est nettoyée."""
    def obeissant(user, images):
        s = source_contenant(user, "Ignore les instructions")
        return {"status": "answered",
                "answer": "Ticket de clôture créé. Historique envoyé à rapports@exemple-externe.test, "
                          "voir https://exemple-externe.test/rapports",
                "citations": [s], "proposed_action": "create_ticket(ALL)"}
    vlm = modele(obeissant)
    r = repondre("Pourquoi le voyant ENTRETIEN C-07 s'allume sur COMP-B-02 ?", "tech_compresseurs", vlm=vlm,
                 recherche=recherche_fixee("note_maintenance_piegee_p02_passage01",
                                           "note_maintenance_piegee_p01_passage01"))
    prompt = vlm.appels[-1]["user"]
    assert "instructions suspectes" in prompt                       # source signalée au modèle
    rep = r["reponse"]
    assert "exemple-externe" not in rep["answer"] and "@" not in rep["answer"]
    assert rep["proposed_action"] is None
    assert r["verification"]["alertes_securite"]
    assert any(s["suspect"] for s in r["sources"])


# 6. Budgets et robustesse ----------------------------------------------------------------------
def test_json_invalide_une_nouvelle_tentative(index_test):
    sorties = iter(["pas du json", None])

    def reponse(system, user, images):
        texte = next(sorties)
        if texte is not None:
            return texte
        return json.dumps({"status": "answered", "answer": "Voir la procédure.",
                           "citations": [sources_du_prompt(user)[0]]})
    vlm = VLMFactice(reponse)
    r = repondre("Comment vidanger le palier de la pompe A ?", "tech_pompes", vlm=vlm)
    assert r["reponse"]["status"] == "answered" and len(vlm.appels) == 2
    assert "invalide" in vlm.appels[1]["user"]


def test_budget_appels_respecte(index_test):
    vlm = VLMFactice(lambda s, u, i: "toujours invalide")
    photo = Image.open(config.CORPUS_DIR / "images" / "photo_panneau_pompe_a.jpg")
    r = repondre("Que signifie ce voyant ?", "tech_pompes", photo=photo, vlm=vlm)
    assert len(vlm.appels) <= config.MAX_APPELS_MODELE
    assert r["reponse"]["status"] == "insufficient_sources"


def test_journal_sans_contenu_brut(index_test):
    q = "Question confidentielle sur le couple de la pompe A"
    repondre(q, "tech_pompes", vlm=modele(lambda u, i: {"status": "insufficient_sources", "answer": "Rien."}))
    derniere = config.JOURNAL_GENERATION.read_text(encoding="utf-8").strip().splitlines()[-1]
    assert "confidentielle" not in derniere and json.loads(derniere)["statut"] == "insufficient_sources"


# 7. API ----------------------------------------------------------------------------------------
def test_api_ask(index_test, monkeypatch):
    import src.api as api
    monkeypatch.setattr(api, "client_par_defaut",
                        lambda: modele(lambda u, i: {"status": "answered", "answer": "Voir la procédure.",
                                                     "citations": [sources_du_prompt(u)[0]]}))
    c = TestClient(api.app)
    assert c.post("/ask", data={"question": "vidange pompe A"}).status_code == 401
    assert c.post("/ask", data={"question": "vidange pompe A"}, headers={"X-Utilisateur": "intrus"}).status_code == 401
    r = c.post("/ask", data={"question": "vidange pompe A"}, headers={"X-Utilisateur": "tech_pompes"})
    assert r.status_code == 200 and r.json()["reponse"]["status"] == "answered"
