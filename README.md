# Instagram → GitHub Pages (Actor de Apify)

Lee las publicaciones **públicas** de una cuenta de Instagram (foto + descripción), sube las fotos
a tu repositorio de GitHub y mantiene un `posts.json`. Tu sitio en GitHub Pages solo lee esos archivos.

```
Apify (Schedule) ──► Actor ──► scraper oficial de Apify ──► repo GitHub ──► tu sitio (GitHub Pages)
                                                         instagram/posts.json
                                                         instagram/img/<id>.jpg
```

**Método de lectura** (campo del Input):

- `Scraper oficial de Apify` (por defecto): el Actor ejecuta `apify/instagram-post-scraper`, que Apify mantiene al día
  cuando Instagram cambia. Cuesta por resultado (unos $2.70 por 1,000 publicaciones en el plan gratuito); cada
  ejecución trae como máximo `maxPosts` y tiene un tope de gasto de $0.25.
- `Directo con proxy`: el Actor pide el perfil él mismo. Es el más barato, pero Instagram suele responder
  HTTP 429 y bloquearlo.

Si Instagram bloquea una ejecución, el Actor falla **sin tocar el repo**: tu sitio sigue mostrando
la última copia buena.

## 1. Token de GitHub

GitHub → Settings → Developer settings → Fine-grained personal access tokens → *Generate new token*.

- **Repository access:** solo el repo de tu sitio.
- **Permissions → Contents:** Read and write.

Guárdalo; lo pegarás en el Input del Actor (el campo es secreto).

## 2. Subir el Actor a Apify

Con la CLI, dentro de esta carpeta:

```bash
npm install -g apify-cli
apify login
apify push
```

(Alternativa: sube esta carpeta a un repo de GitHub y vincúlalo desde Apify Console → Actors → Create new → Link Git repository.)

## 3. Configurar y probar

En Apify Console abre el Actor → **Input** y llena:

| Campo | Ejemplo |
|---|---|
| Usuario de Instagram | `cuenta_publica` |
| Repositorio de GitHub | `tu-usuario/tu-sitio` |
| Rama | `main` |
| Carpeta | `instagram` |
| Token de GitHub | el del paso 1 |
| Método de lectura | Scraper oficial de Apify |
| Proxy | grupo `RESIDENTIAL` (solo se usa para bajar fotos si la descarga directa falla) |

Pulsa **Start**. Al terminar, el estado debe decir algo como `12 publicaciones · 12 fotos nuevas · feed actualizado`,
y en tu repo aparecerán `instagram/posts.json` e `instagram/img/`.

Revisa en la pestaña **Usage** cuánto crédito gastó la ejecución para calcular cuánto te dura el mes.

## 4. Programarlo

Console → **Schedules** → Create new → cron `0 */6 * * *` (cada 6 horas; usa una hora más espaciada si quieres gastar menos) → agrega este Actor como acción.

## 5. Mostrarlo en tu sitio

Copia `ejemplo-sitio/index.html` a tu sitio (o toma su `<script>` y adáptalo). Ajusta la constante `BASE`
si la página no vive en el mismo repo que los datos.

## Notas y límites

- **Costo con el scraper oficial:** publicaciones por ejecución × ejecuciones al mes × ~$0.0027. Por ejemplo,
  12 publicaciones 2 veces al día ≈ 720 resultados/mes ≈ $1.90. Con 4 veces al día ≈ $3.90. El crédito gratuito
  de $5 también cubre el cómputo del Actor, así que empieza con 1-2 ejecuciones al día y revisa **Usage**.
- Si el Actor falla por permisos al llamar al scraper oficial, en la configuración (Settings) del Actor activa
  los permisos completos y vuelve a ejecutarlo.
- Si faltan fotos o descripciones con `basicData`, cambia el nivel de detalle a `detailedData` (cuesta algo más).
- El método directo usa un endpoint **no oficial** de Instagram que puede cambiar o bloquearse sin aviso.
- El proxy residencial cobra por GB. Las fotos ya subidas no se vuelven a descargar y las nuevas se intentan
  bajar **sin** proxy primero.
- Las fotos antiguas que salgan de las últimas N publicaciones no se borran del repo; puedes limpiarlas a mano de vez en cuando.
- El Dataset del Actor guarda una copia de cada ejecución (con URLs temporales de Instagram).
- Usa el Actor con cuentas tuyas o con permiso de su dueño, y respeta los Términos de Uso de Instagram.
