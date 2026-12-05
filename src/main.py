"""Actor de Apify: copia las publicaciones públicas de una cuenta de Instagram
(foto + descripción) a un repositorio de GitHub, listo para mostrarse en GitHub Pages.

Flujo:
  1. Pide el perfil público a Instagram a través del proxy de Apify.
  2. Se queda con las últimas N publicaciones (foto y descripción).
  3. Descarga las fotos nuevas y las sube al repo (las que ya existen se omiten).
  4. Actualiza <carpeta>/posts.json solo si hubo cambios.

Si el scrapeo falla, NO se toca el repo: el sitio sigue mostrando la última copia buena.
"""
from __future__ import annotations

import asyncio
import base64
import json
import random
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Awaitable, Callable

import httpx
from apify import Actor

IG_APP_ID = "936619743392459"
IG_PROFILE_URL = "https://www.instagram.com/api/v1/users/web_profile_info/"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)
GITHUB_API = "https://api.github.com"

# Scraper oficial de Apify para publicaciones de Instagram (cobra por resultado).
OFFICIAL_SCRAPER = "apify/instagram-post-scraper"
# Tope de gasto por ejecución del scraper oficial (12 publicaciones ≈ $0.03).
MAX_SCRAPER_COST_USD = Decimal("0.25")

ProxyGetter = Callable[[], Awaitable["str | None"]]
ImageFetcher = Callable[[str], Awaitable[bytes]]


# --------------------------------------------------------------------------- #
# Instagram
# --------------------------------------------------------------------------- #
def parse_posts(payload: dict, max_posts: int) -> list[dict]:
    """Extrae las últimas publicaciones del JSON de web_profile_info."""
    user = (payload.get("data") or {}).get("user") if isinstance(payload, dict) else None
    if not user:
        raise ValueError(
            "Instagram no devolvió el perfil (usuario inexistente, bloqueo o cambio de formato)."
        )
    if user.get("is_private"):
        raise ValueError("La cuenta es privada: solo se pueden leer cuentas públicas.")
    media = user.get("edge_owner_to_timeline_media")
    if not isinstance(media, dict) or "edges" not in media:
        raise ValueError("Formato inesperado: falta edge_owner_to_timeline_media.")

    posts: list[dict] = []
    for edge in media["edges"]:
        node = edge.get("node") or {}
        shortcode = node.get("shortcode")
        image_url = node.get("display_url")
        if not shortcode or not image_url:
            continue
        caption_edges = (node.get("edge_media_to_caption") or {}).get("edges") or []
        caption = ""
        if caption_edges:
            caption = (caption_edges[0].get("node") or {}).get("text") or ""
        ts = node.get("taken_at_timestamp")
        posted_at = datetime.fromtimestamp(ts, tz=timezone.utc).isoformat() if ts else None
        posts.append(
            {
                "id": shortcode,
                "caption": caption,
                "timestamp": posted_at,
                "permalink": f"https://www.instagram.com/p/{shortcode}/",
                "is_video": bool(node.get("is_video")),
                "image_url": image_url,
            }
        )

    # Las fijadas aparecen primero en Instagram; las ordenamos por fecha (más nueva primero).
    posts.sort(key=lambda p: p["timestamp"] or "", reverse=True)
    return posts[:max_posts]


async def fetch_profile(username: str, get_proxy_url: ProxyGetter, retries: int = 4) -> dict:
    """Pide el perfil con reintentos; cada intento usa una IP nueva del proxy."""
    headers = {
        "User-Agent": USER_AGENT,
        "x-ig-app-id": IG_APP_ID,
        "Accept": "application/json",
        "Accept-Language": "es-MX,es;q=0.9,en;q=0.8",
    }
    last_error = "sin intentos"
    for attempt in range(1, retries + 1):
        proxy_url = await get_proxy_url()
        try:
            async with httpx.AsyncClient(
                proxy=proxy_url, timeout=30, headers=headers, follow_redirects=False
            ) as client:
                resp = await client.get(IG_PROFILE_URL, params={"username": username})
            if resp.status_code == 200:
                return resp.json()
            last_error = f"HTTP {resp.status_code}"
        except (httpx.HTTPError, ValueError) as exc:
            # Solo el tipo de error: el mensaje podría incluir datos del proxy.
            last_error = type(exc).__name__
        Actor.log.warning(f"Intento {attempt}/{retries} falló ({last_error}).")
        if attempt < retries:
            await asyncio.sleep(2 * attempt)
    raise RuntimeError(
        f"No se pudo leer el perfil tras {retries} intentos (último error: {last_error}). "
        "Revisa que el proxy sea RESIDENTIAL y que la cuenta sea pública."
    )


def _normalize_timestamp(value: Any) -> str | None:
    """Convierte la fecha del scraper (ISO o epoch) a ISO 8601 en UTC."""
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value, tz=timezone.utc).isoformat()
    if isinstance(value, str) and value:
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return parsed.astimezone(timezone.utc).isoformat()
        except ValueError:
            return value
    return None


def parse_actor_items(items: list[dict], max_posts: int) -> list[dict]:
    """Convierte los resultados de apify/instagram-post-scraper al formato interno."""
    posts: list[dict] = []
    for item in items:
        if not isinstance(item, dict) or item.get("error"):
            continue
        shortcode = item.get("shortCode")
        image_url = item.get("displayUrl")
        if not shortcode or not image_url:
            continue
        posts.append(
            {
                "id": shortcode,
                "caption": item.get("caption") or "",
                "timestamp": _normalize_timestamp(item.get("timestamp")),
                "permalink": item.get("url") or f"https://www.instagram.com/p/{shortcode}/",
                "is_video": str(item.get("type", "")).lower() == "video",
                "image_url": image_url,
            }
        )
    posts.sort(key=lambda p: p["timestamp"] or "", reverse=True)
    return posts[:max_posts]


async def fetch_via_scraper(
    username: str, max_posts: int, detail_level: str, scraper_id: str = OFFICIAL_SCRAPER
) -> list[dict]:
    """Obtiene las publicaciones ejecutando el scraper oficial de Apify."""
    run_input = {
        "username": [username],
        "resultsLimit": max_posts,
        "skipPinnedPosts": True,
        "dataDetailLevel": detail_level,
    }
    try:
        run = await Actor.call(
            scraper_id,
            run_input=run_input,
            max_items=max_posts,
            max_total_charge_usd=MAX_SCRAPER_COST_USD,
            timeout=timedelta(minutes=5),
            wait=timedelta(minutes=6),
        )
    except Exception as exc:  # permisos, saldo, Actor inexistente…
        raise RuntimeError(
            f"No se pudo ejecutar {scraper_id} ({type(exc).__name__}: {exc}). "
            "Si es un error de permisos, en Settings del Actor activa los permisos completos."
        ) from exc

    status = getattr(getattr(run, "status", None), "value", getattr(run, "status", None))
    if run is None or str(status) != "SUCCEEDED":
        raise RuntimeError(f"El scraper {scraper_id} terminó con estado: {status}.")

    cost = getattr(run, "usage_total_usd", None)
    if cost is not None:
        Actor.log.info(f"Costo del scraper en esta ejecución: ${float(cost):.4f}")

    items = [
        item
        async for item in Actor.apify_client.dataset(run.default_dataset_id).iterate_items(
            limit=max_posts * 2
        )
    ]
    return parse_actor_items(items, max_posts)


async def download_image(url: str, get_proxy_url: ProxyGetter) -> bytes:
    """Descarga una foto: primero directo (no gasta proxy) y, si falla, con proxy."""
    for use_proxy in (False, True):
        proxy_url = await get_proxy_url() if use_proxy else None
        if use_proxy and proxy_url is None:
            break
        try:
            async with httpx.AsyncClient(
                proxy=proxy_url, timeout=60, headers={"User-Agent": USER_AGENT}
            ) as client:
                resp = await client.get(url, follow_redirects=True)
            ctype = resp.headers.get("content-type", "")
            if resp.status_code == 200 and ctype.startswith("image/") and resp.content:
                return resp.content
        except httpx.HTTPError:
            pass
    raise RuntimeError("No se pudo descargar la imagen")


# --------------------------------------------------------------------------- #
# GitHub (API de contenidos)
# --------------------------------------------------------------------------- #
class GitHubRepo:
    def __init__(self, client: httpx.AsyncClient, repo: str, branch: str, token: str):
        self.client = client
        self.branch = branch
        self.base = f"{GITHUB_API}/repos/{repo}/contents"
        self.headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "instagram-a-github-pages-actor",
        }

    async def get(self, path: str) -> tuple[bytes | None, str | None]:
        """Devuelve (contenido, sha) o (None, None) si el archivo no existe."""
        resp = await self.client.get(
            f"{self.base}/{path}", params={"ref": self.branch}, headers=self.headers
        )
        if resp.status_code == 404:
            return None, None
        self._check(resp)
        data = resp.json()
        content = None
        if data.get("encoding") == "base64" and data.get("content"):
            content = base64.b64decode(data["content"])
        return content, data.get("sha")

    async def upsert(
        self, path: str, content: bytes, message: str, overwrite: bool = True
    ) -> bool:
        """Crea o actualiza un archivo. Devuelve True si hizo commit."""
        for attempt in range(3):
            current, sha = await self.get(path)
            if sha and not overwrite:
                return False
            if current is not None and current == content:
                return False
            body = {
                "message": message,
                "content": base64.b64encode(content).decode("ascii"),
                "branch": self.branch,
            }
            if sha:
                body["sha"] = sha
            resp = await self.client.put(
                f"{self.base}/{path}", json=body, headers=self.headers
            )
            if resp.status_code in (409, 422) and attempt < 2:
                await asyncio.sleep(1 + attempt)  # sha desactualizado: reintenta
                continue
            self._check(resp)
            return True
        return False

    @staticmethod
    def _check(resp: httpx.Response) -> None:
        if resp.status_code in (401, 403):
            raise RuntimeError(
                "GitHub rechazó el token (401/403). Verifica que sea válido y tenga "
                "permiso 'Contents: Read and write' sobre el repositorio."
            )
        if resp.status_code == 404:
            raise RuntimeError("GitHub devolvió 404: revisa githubRepo y githubBranch.")
        resp.raise_for_status()


def _join(*parts: str) -> str:
    return "/".join(p.strip("/") for p in parts if p and p.strip("/"))


async def sync_to_github(
    gh: GitHubRepo,
    posts: list[dict],
    username: str,
    folder: str,
    fetch_image: ImageFetcher,
    pause: tuple[float, float] = (0.5, 1.5),
) -> dict:
    """Sube las fotos nuevas y actualiza posts.json solo si cambió."""
    feed_path = _join(folder, "posts.json")
    records: list[dict] = []
    uploaded = 0

    for post in posts:
        rel_image = f"img/{post['id']}.jpg"
        repo_image = _join(folder, rel_image)
        _, sha = await gh.get(repo_image)
        if not sha:
            try:
                data = await fetch_image(post["image_url"])
            except RuntimeError:
                Actor.log.warning(f"Se omite {post['id']}: no se pudo descargar la foto.")
                continue
            await gh.upsert(
                repo_image, data, f"Instagram: foto {post['id']}", overwrite=False
            )
            uploaded += 1
            await asyncio.sleep(random.uniform(*pause))
        records.append(
            {
                "id": post["id"],
                "caption": post["caption"],
                "timestamp": post["timestamp"],
                "permalink": post["permalink"],
                "is_video": post["is_video"],
                "image": rel_image,
            }
        )

    if not records:
        raise RuntimeError("No se pudo preparar ninguna publicación; no se actualiza el feed.")

    old_bytes, _ = await gh.get(feed_path)
    changed = True
    if old_bytes:
        try:
            old = json.loads(old_bytes)
            changed = old.get("username") != username or old.get("posts") != records
        except ValueError:
            changed = True

    if changed:
        feed = {
            "username": username,
            "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "posts": records,
        }
        payload = json.dumps(feed, ensure_ascii=False, indent=2).encode("utf-8")
        await gh.upsert(feed_path, payload, "Instagram: actualizar posts.json")

    return {"posts": len(records), "images_uploaded": uploaded, "feed_updated": changed}


# --------------------------------------------------------------------------- #
# Punto de entrada del Actor
# --------------------------------------------------------------------------- #
async def main() -> None:
    async with Actor:
        inp = await Actor.get_input() or {}
        username = str(inp.get("username", "")).strip().lstrip("@")
        repo = str(inp.get("githubRepo", "")).strip()
        token = str(inp.get("githubToken", "")).strip()
        if not username or "/" not in repo or not token:
            raise ValueError(
                "Faltan datos: username, githubRepo (formato usuario/repo) y githubToken."
            )
        max_posts = max(1, min(int(inp.get("maxPosts", 12)), 50))
        branch = str(inp.get("githubBranch") or "main").strip()
        folder = str(inp.get("githubFolder", "instagram")).strip()

        proxy_cfg = None
        if inp.get("useProxy", True):
            proxy_cfg = await Actor.create_proxy_configuration(
                actor_proxy_input=inp.get("proxyConfiguration")
                or {"useApifyProxy": True, "apifyProxyGroups": ["RESIDENTIAL"]}
            )

        async def get_proxy_url() -> str | None:
            return await proxy_cfg.new_url() if proxy_cfg else None

        source = str(inp.get("source") or "scraper")
        detail_level = str(inp.get("detailLevel") or "basicData")

        Actor.log.info(f"Leyendo publicaciones públicas de @{username} (método: {source})…")
        if source == "direct":
            payload = await fetch_profile(username, get_proxy_url)
            posts = parse_posts(payload, max_posts)
        else:
            posts = await fetch_via_scraper(username, max_posts, detail_level)
        if not posts:
            raise RuntimeError(
                "No se obtuvieron publicaciones con foto; no se modifica el repositorio. "
                "Si usas el scraper oficial, prueba detailLevel = detailedData."
            )
        await Actor.push_data(posts)  # copia de respaldo en el Dataset de Apify

        async with httpx.AsyncClient(timeout=60) as client:
            gh = GitHubRepo(client, repo, branch, token)

            async def fetch_image(url: str) -> bytes:
                return await download_image(url, get_proxy_url)

            result = await sync_to_github(gh, posts, username, folder, fetch_image)

        msg = (
            f"{result['posts']} publicaciones · {result['images_uploaded']} fotos nuevas · "
            + ("feed actualizado" if result["feed_updated"] else "sin cambios")
        )
        Actor.log.info(msg)
        await Actor.set_status_message(msg)
