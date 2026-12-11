"""Client du modèle vision-langage (VLM).

Un seul protocole : l'API « POST /chat/completions » compatible OpenAI, que proposent
- Ollama en local (CPU) : MAINTIDOC_VLM_URL=http://localhost:11434/v1, modèle qwen2.5vl:3b ;
- vLLM ou Ollama sur Colab (GPU) : MAINTIDOC_VLM_URL=https://<tunnel>/v1, modèle Qwen2.5-VL-7B.
Les images partent en base64 (data URI), réduites à MAINTIDOC_VLM_TAILLE_IMAGE pixels.

Le backend « factice » sert aux tests : il ne charge aucun modèle et renvoie ce qu'une fonction
de test décide, ce qui permet de simuler un modèle qui invente une citation ou obéit à une injection.
"""
from __future__ import annotations

import base64
import io
import time
from dataclasses import dataclass, field
from typing import Callable

import httpx
from PIL import Image

from src import config


class ErreurVLM(RuntimeError):
    pass


@dataclass
class SortieVLM:
    texte: str
    duree_ms: int
    tokens_entree: int | None = None
    tokens_sortie: int | None = None


def image_en_data_uri(image: Image.Image, taille: int = config.VLM_TAILLE_IMAGE) -> str:
    im = image.convert("RGB")
    im.thumbnail((taille, taille))
    tampon = io.BytesIO()
    im.save(tampon, format="JPEG", quality=85)
    return "data:image/jpeg;base64," + base64.b64encode(tampon.getvalue()).decode()


@dataclass
class ClientVLM:
    url: str = config.VLM_URL
    modele: str = config.VLM_MODELE
    cle_api: str = config.VLM_API_KEY
    temperature: float = config.VLM_TEMPERATURE
    max_tokens: int = config.VLM_MAX_TOKENS

    @property
    def nom(self) -> str:
        return self.modele

    def generer(self, system: str, user: str, images: list[Image.Image] | None = None,
                timeout: float = 120.0, json_attendu: bool = True) -> SortieVLM:
        contenu: list[dict] = [{"type": "text", "text": user}]
        for im in images or []:
            contenu.append({"type": "image_url", "image_url": {"url": image_en_data_uri(im)}})
        corps = {"model": self.modele, "temperature": self.temperature, "max_tokens": self.max_tokens,
                 "messages": [{"role": "system", "content": system}, {"role": "user", "content": contenu}]}
        if json_attendu:
            corps["response_format"] = {"type": "json_object"}
        entetes = {"Authorization": f"Bearer {self.cle_api}"} if self.cle_api else {}
        t0 = time.perf_counter()
        try:
            r = httpx.post(self.url.rstrip("/") + "/chat/completions", json=corps, headers=entetes,
                           timeout=max(timeout, 5.0))
        except httpx.TimeoutException as e:
            raise ErreurVLM(f"Le modèle n'a pas répondu dans le budget ({timeout:.0f} s)") from e
        except httpx.HTTPError as e:
            raise ErreurVLM(f"Modèle injoignable à {self.url} : {e.__class__.__name__}") from e
        if r.status_code != 200:
            raise ErreurVLM(f"Erreur du serveur de modèle (HTTP {r.status_code}) : {r.text[:200]}")
        d = r.json()
        usage = d.get("usage") or {}
        return SortieVLM(texte=d["choices"][0]["message"]["content"] or "",
                         duree_ms=round((time.perf_counter() - t0) * 1000),
                         tokens_entree=usage.get("prompt_tokens"), tokens_sortie=usage.get("completion_tokens"))


@dataclass
class VLMFactice:
    """Modèle simulé pour les tests. `reponse(system, user, images)` renvoie le texte de sortie."""
    reponse: Callable[[str, str, list], str]
    nom: str = "factice"
    appels: list = field(default_factory=list)

    def generer(self, system: str, user: str, images: list[Image.Image] | None = None,
                timeout: float = 120.0, json_attendu: bool = True) -> SortieVLM:
        self.appels.append({"system": system, "user": user, "images": list(images or [])})
        return SortieVLM(texte=self.reponse(system, user, list(images or [])), duree_ms=1)


def client_par_defaut():
    if config.VLM_BACKEND == "factice":
        raise ErreurVLM("Backend factice : passez un VLMFactice explicitement (tests)")
    return ClientVLM()
