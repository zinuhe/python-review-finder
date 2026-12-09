# ESTADO: python-review-finder

Archivo de estado para Jimmy. Diseño en `docs/design.md`.

## Para retomar en otra sesión (actualizado 2026-12-09)

- **Jimmy correrá el reporte completo en su casa** (2026-12-09): la lista de pasos para una máquina nueva y el estimado de tiempo están en `README.md` ("Running it on another machine" y "How long a run takes"). Nada de la corrida completa se ha medido todavía: al volver, anotar aquí el tiempo real, qué fuentes salieron "no disponibles" y si Amazon encontró el B0F291YTTT.

- Último commit de código subido: `17ba532` (videos de YouTube; antes `6e1ecc2`, Reddit por Decodo; `81ed8b2`, el navegador dedicado ya no roba el foco: arranque sin ventana y pestañas en segundo plano por CDP; `a4919c5`, regla de tienda canadiense por país de Shopify, y `9f17887`, widgets Okendo, Yotpo y Stamped). Después van `c40d406` y `ea3eae9`, solo notas de este archivo. 354 tests pasan; `ruff check .` y `mypy app` limpios.
- **Videos de YouTube (2026-12-09, commit `17ba532`):** `--video-provider off|decodo|api` agrega "Videos relacionados" al final del reporte y de la página. Detalle en "Estado actual". 452 tests; `ruff` y `mypy app` limpios. Falta la clave de la API oficial (`REVIEW_FINDER_YOUTUBE_API_KEY`): esa mitad solo se probó con respuestas simuladas.
- **Decodo para Reddit (2026-12-09, commit `6e1ecc2`):** terminado y probado: `--reddit-provider decodo`, `review-finder decodo-usage` y `review-finder web`. Detalle en "Estado actual". 404 tests pasan; `ruff` limpio; `mypy app` limpio. La clave va en `.env` (git lo ignora; `.env.example` es la plantilla) como `REVIEW_FINDER_DECODO_KEY`.
- Cómo probar a mano: `review-finder run <url>` escribe `report-<clave>.md` y `.html`. Productos de prueba: Eonfit E2 (`https://www.eonfitfitness.com/en-ca/products/eonfitomni-e2-2-0-power-rack-ca`, Judge.me + amazon.ca B0F291YTTT), tentree.ca (Okendo), `https://frankandoak.com/products/mens-woven-shirt-optic-white-2mwc002fe-whi` (Yotpo), `https://provinceofcanada.com/products/blair-rugby-shirt-unisex` (Stamped). Frank And Oak responde 429 a httpx: se lee con el navegador dedicado; nunca esquivar un 429.
- **Próximo paso pedido por Jimmy (2026-12-07, pospuesto porque se iba):** generar el reporte del Eonfit E2 con el link de la tienda, para tener en una sola página las reseñas de la tienda (Judge.me, ~55) y las de Amazon (amazon.ca encuentra el ASIN por marca y modelo: ~15 de Canadá y ~20 de EE. UU.). Hasta ahora había dos páginas separadas: una del link de Amazon (35 reseñas, sin la tienda) y otra del link de la tienda generada antes de la paginación de Amazon. Sin VPN, con Ollama corriendo y la sesión de amazon.ca abierta en Brave; tarda varios minutos (resúmenes):
  `review-finder run "https://www.eonfitfitness.com/en-ca/products/eonfitomni-e2-2-0-power-rack-ca" --no-cache`
  Luego abrir el `report-<clave>.html` y revisar: que amazon.ca encontró el B0F291YTTT (si no, queda sin Amazon y conviene ver por qué en `--verbose`), conteos por círculo y que una misma reseña no salga dos veces.
- Siguientes pasos posibles, en el orden en que salieron (Jimmy elige): Reddit (Jimmy iba a probar reddit.com/prefs/apps: la API nueva requiere aprobación de Reddit); login de amazon.com; sección "Opinión de expertos" (Garage Gym Reviews, BarBend: gratis, pero son reseñas largas de expertos, no de compradores); filtros y búsqueda en la página. Detalle en "Pendiente".
- Reglas de Jimmy que siguen: commit y push solo cuando lo pide; sin "Co-Authored-By: Claude" ni "Generated with Claude Code"; correo del repo `zinuhe@users.noreply.github.com`; nada de fuentes de pago; nunca escribir contraseñas ni 2FA de Amazon; ante un CAPTCHA, parar; cada arreglo con un test que falle con el código viejo; sin tests para la página HTML por ahora.

## Estado actual

- Tareas 1 a 11 y 13 del plan v1 terminadas; tarea 12 (Amazon): **código hecho, checkpoint manual con login pendiente**. Componentes: settings, modelos, caché, fuentes (Judge.me, Reddit, Amazon), identificación del producto, resumidor (PydanticAI + Ollama), reporte en Markdown, orquestador, CLI (Typer) y docs.
- Tarea 12 (2026-12-07): `app/browser.py` (`DedicatedBrowser`: navegador dedicado por CDP) y `app/sources/amazon.py` (amazon.ca para Quebec y Canadá, amazon.com para EE. UU.), comando `review-finder login`. **Amazon no está verificado contra páginas reales**: los selectores (todos en `SELECTORS`) y las fixtures `tests/fixtures/amazon_*.html` se escribieron a mano a partir del markup conocido de Amazon, sin cargar ninguna página de Amazon.
- Ola de correcciones de la revisión final (2026-12-07) aplicada: hallazgos 1-10 y 12-15 de `.superpowers/sdd/plan/final-findings.md` (detalle en `final-fix-report.md`, misma carpeta).
- Tests: 351 pasan (`pytest -q`); `ruff check .` y `mypy app` limpios.
- **Primera corrida real (2026-12-07)**, Eonfit sin VPN: el reporte salió completo con 55 reviews de Judge.me (1 de Quebec), 9 fotos, Reddit 403 y Amazon pidiendo login. Para llegar ahí:
  - La tienda respondía 429 a cualquier cliente HTTP de Python (con User-Agent de Chrome o uno honesto), aunque `curl` recibía 200. Ahora la página del producto y su `.json` de Shopify se leen con el navegador dedicado (Brave por defecto); si el navegador no arranca, se piden por HTTP.
  - El User-Agent es uno solo y honesto: `USER_AGENT` en `app/http.py` (`python-review-finder/0.1 (personal research tool)`).
- Calidad del reporte (2026-12-07, pedido de Jimmy: ver todas las reseñas agrupadas):
  - El reporte lista **todas** las reseñas con texto completo, agrupadas en Positivas (4–5), Mixtas (3 o sin nota), Negativas (1–2) y Posibles falsas (marcadas por el modelo, con motivo; salen de su grupo de estrellas). Numeración única en orden de impresión; los resúmenes citan esos números, ordenados, y acortan a "y N más" pasadas 6. Ya no hay apéndice "Reseñas citadas" ni sección de fotos por círculo: las fotos van con su reseña. El enlace de la reseña no se repite si es la página del producto.
  - Cada círculo muestra una línea de conteos (por grupo e importadas), también si su resumen falló.
  - Resumidor: una idea por afirmación (más de `MAX_CLAIM_CHARS` = 240 caracteres → un reintento, luego se acepta); los alias (r1...) no pueden ir en los textos (reintento; en el último intento se quitan); nuevas `suspects` (review_id + motivo) validadas como las citas; pistas calculadas por código en el prompt (≥3 reseñas el mismo día, textos de menos de 10 caracteres, importadas). Una queja recurrente igual a un "En contra" no se repite.
  - Judge.me: `Review.origin` sale de la marca de transparencia (`another_provider` = importada de otra plataforma, `store_visitor`, `store_invitation`). En Eonfit, 52 de 55 reseñas son importadas.
  - La reseña con texto "FALSE" es real: Judge.me guarda literalmente `<p>FALSE</p>` (importación rota de otra plataforma).
  - pydantic-ai ya no imprime su banner (la CLI fija `PYDANTIC_AI_NO_BANNER=1`).
- Límites del 14B vistos en la corrida real (no se arreglan con código):
  - Copia la misma lista de citas en afirmaciones distintas.
  - Traduce mal a veces ("Super délais de livraison" = entrega excelente, lo leyó como entrega larga).
  - Marca reseñas por ser importadas o por estar en francés pese a la instrucción.
  - Probar el modo Claude cuando exista.
- **Amazon probado con login real (2026-12-07):** amazon.ca encontró el Eonfit E2 por marca y modelo y trajo 10 reseñas reales (todas de Canadá, compra verificada, con fecha, enlace propio y fotos); los selectores funcionan. amazon.com no devolvió reseñas y el círculo EE. UU. se saltó. **Paginación arreglada (2026-12-07):** comprobado en amazon.ca que `?pageNumber=N` se ignora (la página 2 repite la 1) y que no hay enlace "Next page"; las demás reseñas llegan con el botón "Show 10 more reviews" (`data-hook="show-more-button"`, con un token que arma el JS). Ahora el navegador abre `/product-reviews/<ASIN>` y aprieta ese botón (`DedicatedBrowser.load_more`) hasta 4 veces, 3 s antes de cada clic, mientras cada clic agregue reseñas: hasta 50. Con el E2 (B0F291YTTT) trajo las 35 (15 de Canadá, 20 de EE. UU.). **EE. UU. desde amazon.ca (2026-12-07, pedido de Jimmy):** amazon.ca también alimenta el círculo EE. UU. con las reseñas que dicen "Reviewed in the United States" (las que no muestran país siguen siendo de Canadá). Como amazon.ca y amazon.com comparten los ids de reseña, el orquestador cuenta una sola vez la misma reseña de Amazon dentro de un círculo (`_same_review`). En la primera corrida EE. UU. trajo solo 5: tras un clic Amazon agrega las reseñas antes de volver a dibujar el botón, y el código leía "no hay botón" como "no hay más". Ahora espera la pausa y hasta 5 s a que el botón vuelva, y deja en el registro (`--verbose`) por qué paró.
- **Página HTML (2026-12-07, diseño en `docs/superpowers/specs/2026-12-07-html-report-design.md`):** `run` escribe `report-<clave>.html` al lado del `.md`. Un solo archivo con los datos en JSON y `app/web/report.js` + `report.css` en línea; sin frameworks; textos con `textContent`. Muestra lo mismo que el Markdown (mismos números y grupos, vía `report.Listing`), grupos plegables, citas que llevan a la reseña y botón "y N más". Revisada en el navegador (claro y oscuro). Sin pruebas nuevas en v1 por decisión de Jimmy.
- **Producto en la página (2026-12-07, diseño en `docs/superpowers/specs/2026-12-07-product-details-and-photos-design.md`):** arriba, el link tal como se pasó y las fotos del producto en miniatura (8 y botón "ver las N"; cada una abre la foto real). Tarjeta "Características": marca, opciones, tabla de variantes (precio sin moneda, SKU) y descripción de la tienda en texto plano. Al final, "Fotos de las reseñas" con el número de la reseña; dentro de cada reseña, miniaturas en vez de enlaces. Datos: `Product.images/description/options/variants`, del `.json` de Shopify (ahora se lee siempre en tiendas Shopify, aunque el JSON-LD baste para identificar) y del JSON-LD (`image`, `description`). Las fotos cargan de internet; las miniaturas piden `width=240` a Shopify y Judge.me; en Amazon se quita el sufijo de tamaño para la foto real. **Características de Amazon (2026-12-07):** con un link de Amazon, la página del producto da las fotos (`"hiRes"` del script de imágenes, o `#landingImage`), los puntos de "About this item", la ficha técnica (`#detailBullets_feature_div` y tablas de especificaciones; sin ASIN ni la nota de la tienda) en `Product.specs`, y opciones y variantes (con su ASIN, sin precio: Amazon solo muestra un rango) de los datos del selector de variantes. Miniaturas de Amazon con `._SL240_.`.
- **Más widgets de reseñas de Shopify (2026-12-07, diseño en `docs/superpowers/specs/2026-12-07-shopify-review-widgets-design.md`):** Okendo, Yotpo y Stamped, leídos de sus endpoints públicos (los mismos que usa el widget de la tienda). `app/sources/widgets.py` detecta en la página del producto qué widgets hay y sus ids públicos (`Product.widgets`); cada fuente, Judge.me incluido, corre solo si su widget está (antes Judge.me daba 404 y salía "no disponible" en tiendas que usan otro). Las tres agrupan reseñas de varios productos de la tienda; se guardan solo las del producto. Nuevos orígenes: "incentivada (recibió algo a cambio)" y "copiada de otra tienda de la marca". Probado en tiendas reales: tentree.ca (Okendo, 14 reseñas, 1 de Quebec), frankandoak.com (Yotpo, 28), provinceofcanada.com (Stamped, 4 de 171 agrupadas), Eonfit sigue con sus 55 de Judge.me. **Regla de tienda canadiense (2026-12-07, `a4919c5`):** antes era solo dominio `.ca` o locale `-ca`, y dejaba fuera marcas canadienses con dominio `.com`. Ahora también cuenta `Product.store_country == "CA"`, leído de `Shopify.country = "CA"` en la página del producto (`store_country()` en `app/sources/widgets.py`). Se usa el país y no la moneda: Eonfit dice país CA con moneda USD. Comprobado con la regla activa: frankandoak.com (Yotpo, 28 en Canadá, 2 de Quebec) y provinceofcanada.com (Stamped, 4). Límite: `Shopify.country` es el mercado para el que se sirve la página; una tienda extranjera que vende en Canadá también puede decir "CA" a un visitante de Canadá. No se encontró otra señal del país de la tienda (`/meta.json` responde 403; varias tiendas de EE. UU. bloquean curl, no se pudo comprobar qué dicen). Loox, Junip, Reviews.io y Fera no aparecieron en las tiendas revisadas.
- **Decodo para Reddit (2026-12-09, commit `6e1ecc2`):** Reddit sigue dando 403 al JSON anónimo; Decodo (Web Data API, `POST https://data.decodo.com/v1/scrape`, `Authorization: Bearer`) lo lee como páginas renderizadas.
  - **Lo que se probó con la clave real:** la búsqueda JSON de Reddit falla siempre (código 613, con o sin `headless` ni `geo`); `old.reddit.com` devuelve una página sin resultados; **`www.reddit.com/search/?q=...` y las páginas de hilo funcionan con `"headless": "html"` y `"geo": "Canada"`**. Cada página tarda 15 a 25 s; el HTML pesa 0,6 a 1 MB. Decodo no documenta una plantilla de Reddit: se usa `/scrape` genérico.
  - **Código:** `app/decodo.py` (`DecodoClient.render(url)` y `DecodoUsage`: cuenta mensual en `~/.review-finder/decodo-usage.json`, separa páginas cobradas de tareas fallidas, tope `REVIEW_FINDER_DECODO_MONTHLY_CAP`, 10 000 por defecto; la clave es `SecretStr` y no aparece en errores). `app/sources/reddit_decodo.py` (`RedditDecodoSource`, nombre `reddit-decodo`): busca (una página por subreddit; USA busca en todo Reddit), toma hasta 5 hilos por círculo (en el orden de la búsqueda) y lee los `<shreddit-comment>` con su `<div slot="comment">`; un hilo que falla se salta si otro funciona; si hay hilos pero ningún comentario parsea, es un error y no un resultado vacío (por si Reddit cambia el HTML). Solo lee los comentarios que vienen en la primera carga del hilo (en uno de 27 comentarios venían 15).
  - **Selector (la "fábrica"):** `Settings.reddit_provider` (`native` por defecto, `decodo`), variable `REVIEW_FINDER_REDDIT_PROVIDER` o `--reddit-provider` en `run`; `build_reddit_source` en `app/cli.py` elige la clase. Solo una de las dos fuentes de Reddit se registra por corrida. `run` con `decodo` y sin clave sale con código 1 antes de la corrida larga.
  - **Gasto:** `review-finder decodo-usage` muestra el conteo local del mes. Es solo local: empezó vacío y no incluye las 3 páginas que se pidieron a mano al probar; la API de Decodo no tiene endpoint de peticiones restantes (los de estadísticas son de la API de proxies y dan 400 en una cuenta solo de Web Data API). El dashboard de Decodo es la cifra real. Según su guía, los fallos 500, 524 y 613 no se cobran.
  - **Página web:** `review-finder web [--port 8765]` (`app/webui.py`, solo biblioteca estándar, solo `127.0.0.1`): link, selector de Reddit (native o decodo) y "ignorar la caché"; lanza `review-finder run` en un subproceso (desde la carpeta donde se arrancó, para encontrar `.env`), muestra el registro y abre el reporte HTML desde `~/.review-finder/web/<id>/`. Rechaza otros `Host` y `Origin`. No tiene opciones por círculo porque la CLI no las tiene.
  - **Prueba real (2026-12-09):** `RedditDecodoSource.fetch` sobre el Eonfit E2, círculo USA, 3 hilos: 4 páginas cobradas, 3 comentarios que mencionan el producto (r/GarageGym). No se corrió `review-finder run` completo con Decodo (falta Ollama y el resumen).
  - **Tests:** `tests/test_decodo.py`, `test_reddit_decodo.py`, `test_cli_decodo.py`, `test_webui.py` y fixtures `decodo_reddit_*.html` (hechas a mano con la forma del HTML real). Se comprobó con 8 mutaciones (tope, cobro de fallos, cabecera de clave, `Host`, esquema del link, bots, máximo de hilos, clave ausente) que cada una hace fallar un test. `tests/conftest.py` ahora entra a una carpeta temporal en cada test para que el `.env` real (con la clave) no se lea.
  - **Reglas:** Decodo es opcional y explícito, nunca el predeterminado. Los términos de Reddit prohíben el scraping automatizado y Decodo no lo cambia (README). Amazon sigue con el navegador dedicado: las notas de Decodo solo confirman plantillas de producto y precio, no de reseñas; no se probó. Monid queda descartado (cobra por llamada y Jimmy quiere solo gratis).
- **Videos relacionados de YouTube (2026-12-09, commit `17ba532`):** idea de Jimmy ("videos de YouTube" en Pendiente); se hizo con dos proveedores intercambiables y apagado por defecto.
  - **Prueba real de Decodo (3 peticiones):** `{"target":"youtube_search","query":...}` devuelve en `results[0].content` una lista de 20 `videoRenderer` crudos de YouTube (`videoId`, `title.runs[].text`, `longBylineText.runs[0].text` = canal, `publishedTimeText.simpleText` = "1y ago", `viewCountText.simpleText` = "14,282 views", `lengthText.simpleText`). `youtube_metadata` (por ID) trae título, descripción, vistas, likes, comentarios (cantidad), fecha, `is_transcript_available`; `youtube_subtitles` (por ID) trajo la transcripción automática de un video de 17 min (862 eventos, 16 739 caracteres) en `content.auto_generated.en.events[].segs[].utf8`. No hay plantilla de comentarios. Las 3 peticiones se cobraron (el contador local las muestra desde que se usa `DecodoClient`; las de la prueba suelta se sumaron a mano).
  - **Código:** `app/videos.py` (`VideoSource`; `DecodoVideoSource`, nombre `youtube-decodo`, 1 `youtube_search` por corrida; `YoutubeApiSource`, nombre `youtube-api`, `search.list` + `videos.list` con la clave en la cabecera `x-goog-api-key`, nunca en la URL, y errores como `HTTP 403: quotaExceeded`). `DecodoClient.scrape(body)` generaliza `render(url)` a plantillas. `Video` y `Report.videos` en `app/models.py`; `ReviewFinder(..., videos=...)` busca después de los círculos, con caché de 7 días (`FileCache.get_videos/put_videos`, no guarda listas vacías); un fallo se anota en "Fuentes no disponibles" y no tumba el reporte. Reporte Markdown y página HTML muestran la sección al final (`video_meta` en `app/report.py`, `videos()` en `app/web/report.js`; se revisó en el navegador con datos reales).
  - **Selector:** `Settings.video_provider` (`off` por defecto), `REVIEW_FINDER_VIDEO_PROVIDER` o `--video-provider` en `run`, y selector en la página web. `missing_key` en `app/cli.py` sale con código 1 antes de la corrida larga si falta la clave del proveedor elegido.
  - **Relevancia (cómo se descartan videos de otros productos):** el título o el canal deben mencionar la marca al inicio de una palabra ("EonfitOmni" cuenta) o un token de modelo (letras y dígitos, como "E2"); los que nombran el modelo van primero. Límite visto en la prueba real: videos de otros modelos de la misma marca (E1, E5, EL2) también pasan. Máximo `REVIEW_FINDER_YOUTUBE_MAX_VIDEOS` (8).
  - **Costo:** Decodo, 1 petición por corrida; API oficial, 101 unidades de cuota por corrida (10 000 al día por proyecto, valores por defecto de YouTube sin verificar en tu proyecto). Decodo para YouTube va contra los términos de YouTube; la API oficial es la vía permitida.
  - **Pendiente de esto:** clave real de la API oficial para probar esa mitad; usar `youtube_metadata` y `youtube_subtitles` para descartar mejor y resumir las transcripciones con el modelo (no se hizo: hoy son solo enlaces).
  - **Tests:** `tests/test_videos.py`, `test_videos_report.py`, ampliaciones de `test_cli_decodo.py` y `test_webui.py`, fixture `decodo_youtube_search.json` (recortada de la respuesta real). 12 mutaciones (cabecera de la clave, filtro, máximo, razón del error, fallo no fatal, caché, clave faltante, sección del reporte, enlace seguro, opción de la web, orden por modelo) hacen fallar un test cada una.
- Fuentes registradas: Judge.me, Okendo, Yotpo y Stamped (tiendas Shopify), Reddit (nativo: 403 sin OAuth, sale como "no disponible"; o `reddit-decodo` con `--reddit-provider decodo`), amazon.ca y amazon.com.
- Círculo EE. UU.: el orquestador pregunta primero a las fuentes de tienda (amazon.ca, con las reseñas de EE. UU. que muestra, y amazon.com); si ninguna devuelve reseñas, anota sus errores como no disponibles y salta el círculo entero (sin Reddit ni resumen). Si hay reseñas, suma las fuentes no-tienda y resume.
- Commits solo cuando Jimmy los pide; los subidos están en la nota de contexto (`Projects/review-finder.md` en Obsidian).

## Decisiones

- Review.id global: `fuente:id_nativo`, para evitar colisiones entre fuentes en citas y dedupe.
- `Summarizer(settings, model=None)`: el orden del plan era inválido en Python.
- CI instala `requirements-dev.txt` y corre pytest, `ruff check .` y `mypy app` (matriz ubuntu/macos, 3.14/3.15).
- El círculo EE. UU. corre solo si una fuente *de tienda* lo soporta (`ReviewSource.is_store`; Reddit es False). Cuando corre, corren todas las fuentes que lo soportan.
- Si falla el resumen de un círculo (incluido `UnexpectedModelBehavior` tras reintentos) se registra "resumen <círculo>" como no disponible y la corrida sigue; lo mismo para el veredicto.
- Un `put` de caché que falla (OSError) no descarta las reviews ya obtenidas.
- `Claim.review_ids` exige al menos un id (min_length=1), por eso no hay citas vacías.
- Orden fijo de círculos en el reporte: Quebec, Canadá, EE. UU.; las URLs se sanean antes de ir al Markdown.
- `--out`: `check_output_path` crea las carpetas padre que falten; si no puede (o el padre no es escribible) sale con exit 1 antes de la corrida larga. Parqueado: un archivo de solo lectura ya existente pasa el chequeo y falla limpio al escribir.
- Tarea 12 después de la 13: el DNS de las tiendas está bloqueado y requiere el login manual de Jimmy.
- Resumen fallido ≠ sin evidencia: `CircleSummary.summary_failed` conserva `evidence_count`; el reporte dice "Se encontraron N reseñas, pero no se pudo generar el resumen"; los círculos fallidos no entran al prompt del veredicto y, si fallan todos los que tenían reseñas, el veredicto es "No se pudo generar el veredicto." La CLI escribe el reporte igual pero sale con código 2 y una pista sobre Ollama.
- Preflight del modelo: antes de consultar fuentes, `run` pide `GET {ollama_base_url}/models` y sale con código 1 si Ollama no responde o falta el modelo. Se salta cuando el modelo se inyecta (tests).
- `ReviewFinder.run` devuelve las reseñas por círculo (`dict[Circle, dict[str, Review]]`): cada círculo usa su propia copia (fotos de Quebec ya no se pierden).
- Citas: números de la lista completa "Todas las reseñas" (agrupada por estrellas y posibles falsas), consistentes en todo el reporte. Solo URLs http(s) se vuelven enlaces.
- El modelo cita alias cortos (`r1`..`rN`, por círculo) en vez de los uuid; el código los traduce. En el último intento se descartan las afirmaciones con alias desconocidos en vez de fallar el círculo.
- Caché: TTL de 7 días por mtime (configurable en `FileCache(root, ttl=...)`); no se guardan resultados sin reseñas. Judge.me lanza `SourceError` si hay bloques de reseñas pero no se pudo parsear ninguno. La clave por SKU incluye el host de la tienda (`sku-<host>-<sku>`).
- Judge.me acepta cualquier locale canadiense como primer segmento (`/en-ca/`, `/fr-ca/`); un 404 del widget dice que la tienda quizá no usa Judge.me.
- La CLI informa por separado las fuentes no disponibles y los pasos del modelo que fallaron. Los errores se registran con traceback (DEBUG para `SourceError`, WARNING para lo demás).
- `pip install -e .` instala el comando `review-finder`; `report-*.md` está en `.gitignore`.
- Amazon (tarea 12):
  - Navegador Chromium real (Brave por defecto, `REVIEW_FINDER_BROWSER_EXECUTABLE`) con perfil propio en `~/.review-finder/browser-profile`, lanzado con `--remote-debugging-port` si nadie escucha en el puerto; Playwright `connect_over_cdp`. **Sin quitar el foco** (pedido de Jimmy, medido en macOS): arranca con `--no-startup-window` (un arranque normal, incluso con `open -g`, pone a Brave al frente) y `--disable-backgrounding-occluded-windows`; las pestañas se abren en segundo plano con CDP `Target.createTarget` (`new_page` de Playwright trae la ventana al frente). Solo `login` (`show`) pone su pestaña al frente. `close()` solo desconecta: el navegador queda abierto. Una sola `DedicatedBrowser` compartida por amazon.ca y amazon.com, abierta al primer uso y cerrada al final de `run`/`identify`.
  - Login a mano con `review-finder login [--market ca|com]` (abre "Tu cuenta", que manda al formulario de login). El código nunca toca contraseñas, 2FA ni cookies.
  - Página de login → `LoginRequired` ("run `review-finder login --market ca`"); la fuente lo recuerda y no vuelve a cargar. CAPTCHA → `CaptchaDetected` y la sesión queda detenida para el resto de la corrida (ninguna fuente Amazon vuelve a cargar). Nunca se intenta resolver ni esquivar. Navegador que no arranca → `SourceError` (Amazon "no disponible"), la corrida sigue.
  - El orquestador registra `LoginRequired`/`CaptchaDetected` como fallos esperados (DEBUG), igual que `SourceError`, para no mostrar un traceback.
  - Ritmo: 3 s antes de cada carga (sleep inyectable), máximo 5 tandas de reseñas por producto y mercado (la primera y 4 clics en "Show 10 more reviews", 3 s antes de cada clic); para cuando el botón desaparece o un clic no agrega reseñas. Quebec y Canadá reutilizan las páginas ya leídas de amazon.ca.
  - ASIN: de `Product.identifiers["asin"]`; si no está, búsqueda en Amazon por marca + título y primer resultado con la marca y un token de modelo (con dígito; si el título no tiene, dos palabras de 4+ letras). Sin coincidencia o sin marca → `[]`.
  - URL de Amazon (`/dp/` o `/gp/product/`): `identified_by="asin"`; título y marca de la página con el navegador; sin navegador, título desde el slug de la URL. Nunca se pide con httpx.
  - Filtro por país: amazon.ca solo conserva reseñas "Reviewed in Canada" y amazon.com solo las de Estados Unidos (las de país desconocido se conservan); después, Quebec aplica `is_quebec`.
  - Un arranque o conexión fallida del navegador se recuerda (no se relanza en cada carga). CDP y sonda en 127.0.0.1.
  - CAPTCHA al identificar el producto: se detiene la sesión y se identifica por la URL.
  - Token de modelo para la búsqueda: letra y dígito (no "2" ni "50"). El id de reseña pierde el prefijo `customer_review-`.
  - Filtro de Quebec compartido con Judge.me en `app/sources/language.py`.
  - HTML con `html.parser` de la biblioteca estándar y un subconjunto pequeño de CSS (`app/sources/dom.py`), para no sumar dependencias.

## Pendiente

- Videos de YouTube: hecho con Decodo y la API oficial (ver "Estado actual"). Falta probar la API oficial con una clave real y, si se quiere, usar metadatos y transcripciones para filtrar y resumir.
- Corrida manual de Amazon (checkpoint de la tarea 12): `review-finder login`, login a mano, luego `review-finder run` con un producto. Revisar en DevTools cada selector de `SELECTORS` (reseña, estrellas, título, cuerpo, fecha, compra verificada, fotos, "Show 10 more reviews", resultados de búsqueda, `#productTitle`, `#bylineInfo`, CAPTCHA, login) y la URL de login (`/gp/css/homepage.html`). (Paginación y página del producto ya revisadas el 2026-12-07.)
- Si las páginas reales rompen `app/sources/dom.py`, cambiarlo por selectolax o lxml.
- Reddit: la API oficial requiere crear una app de Reddit (credenciales de Jimmy) y, desde fines de 2025, que Reddit apruebe el acceso. Jimmy iba a probar reddit.com/prefs/apps; las credenciales irían por variable de entorno, nunca en el chat ni en el repo. Mientras tanto, `--reddit-provider decodo` lee Reddit por Decodo (ver "Estado actual"); queda por correr `review-finder run` completo con Decodo y comparar el reporte con el de la API oficial cuando esté aprobada.
- Decodo: probar si su plantilla de Amazon trae reseñas (hoy solo producto y precio están confirmados); si no, el navegador dedicado se queda. Subir la cobertura de comentarios de Reddit (hoy solo los de la primera carga del hilo).
- amazon.com: necesita su propio login (`review-finder login --market com`); hoy el círculo EE. UU. sale de las reseñas de EE. UU. que muestra amazon.ca.
- Sección "Opinión de expertos" (idea de 2026-12-07): Garage Gym Reviews y BarBend para equipo de gimnasio. Sin decidir cómo buscar el artículo del producto ni cómo mostrarlo aparte de las reseñas de compradores.
- Otros widgets de Shopify: Loox, Junip, Reviews.io y Fera (no aparecieron en las tiendas revisadas; agregar cuando aparezca una tienda que los use).
- Los widgets y Judge.me no descartan reseñas cuyo país explícito no es Canadá.
- Página HTML: filtros y búsqueda.
- Más tiendas: Walmart, Canadian Tire, Best Buy.
- Modo con modelo Claude (cambiar el modelo, no el código).
- Descripción de fotos de las reviews.

## Detalles menores diferidos

Settings / modelos
- Inmutabilidad superficial de los campos lista; el test de inmutabilidad solo cubre Review.

Caché
- Sin encoding utf-8 explícito (arrastrado); el nombre de fuente no se valida en la ruta; `startswith` laxo.
- `product_key` como nombre de archivo (las claves ya se slugifican).

Producto
- `_types` no hasheable (arrastrado a la tarea 6).

Judge.me
- `per_page` sin limitar a 30 ni por abajo; sin tests de dedupe ni de `max_pages`; el test del clamp lee un atributo privado.
- Apóstrofe curvo en `_WORD`; `_plain` pega los `<br>`; `</div>` anidados; sin tests de entidades HTML.
- Rating NaN aceptado; variable `url` sombreada.

Reddit
- Caso negativo de k7 excluido por filtro de autor; el test de `max_threads` depende del orden.
- `fromtimestamp` puede desbordar y escapa; tokens genéricos cuando no hay marca; la marca se quita sin límites de palabra.
- El `sleep` no se basa en timestamps (ráfaga si hay concurrencia); se repite la descarga de un hilo entre subreddits.

Resumidor
- Título sin truncar; encabezado "Resumen parcial 0" en el prompt del veredicto.
- Tests "nunca se llama" vía AssertionError; el test del modelo por defecto solo prueba la construcción.
- El texto de la review no se sanea de saltos de línea en `format_review` (un "[id]" falso podría confundir; los ids igual se validan).
- Primer ítem demasiado grande sin test; el test de merge-id cubre solo el primer id.

Reporte
- Una comilla invertida en un id rompe el code span; fotos sin dedupe (ni por URL cruda).
- Veredicto aplanado a una línea; resúmenes duplicados por círculo se colapsan en silencio; `&` sin escapar.
- `safe_url` ignora tabs, saltos de línea y barras invertidas.

Orquestador
- Faltan tests de caché mezclada con vivo, mismo id en dos fuentes y "no disponible" una vez por círculo.
- El test de dedupe first-wins no distingue al ganador; `reviews_by_id` se sobrescribe entre círculos (el campo `circle` queda con el último).
- `Exception` genérica oculta errores de programación como "no disponible".

CLI
- El test reddit-usa tiene un nombre que exagera lo que prueba.
