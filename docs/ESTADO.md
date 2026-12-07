# ESTADO: python-review-finder

Archivo de estado para Jimmy. Diseño en `docs/design.md`.

## Estado actual

- Tareas 1 a 11 del plan terminadas: settings, modelos, caché, fuentes (Judge.me, Reddit), identificación del producto, resumidor (PydanticAI + Ollama), reporte en Markdown, orquestador y CLI (Typer). Tarea 13 (docs) hecha antes que la 12.
- Ola de correcciones de la revisión final (2026-12-07) aplicada: hallazgos 1-10 y 12-15 de `.superpowers/sdd/plan/final-findings.md` (detalle en `final-fix-report.md`, misma carpeta).
- Tests: 168 pasan (`pytest -q`); `ruff check .` y `mypy app` limpios.
- El pipeline está probado solo con fixtures. **Todavía no hubo una corrida real**: la VPN bloquea el DNS (de sistema y 1.1.1.1:53); la CLI maneja el fallo con un mensaje claro y exit 1.
- Fuentes registradas: Judge.me (tiendas Shopify) y Reddit (hoy devuelve 403 sin OAuth, sale como "no disponible").
- El círculo EE. UU. no corre hasta que haya una fuente de tienda que venda allá (Amazon.com).
- No hay commits (regla de Jimmy): el trabajo aceptado queda en el índice de git.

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
- Citas: un número por reseña citada (no por URL), consistente en todo el reporte, con el apéndice "Reseñas citadas" (fuente, fecha, puntuación, extracto de 150 caracteres, enlace). Solo URLs http(s) se vuelven enlaces.
- El modelo cita alias cortos (`r1`..`rN`, por círculo) en vez de los uuid; el código los traduce. En el último intento se descartan las afirmaciones con alias desconocidos en vez de fallar el círculo.
- Caché: TTL de 7 días por mtime (configurable en `FileCache(root, ttl=...)`); no se guardan resultados sin reseñas. Judge.me lanza `SourceError` si hay bloques de reseñas pero no se pudo parsear ninguno. La clave por SKU incluye el host de la tienda (`sku-<host>-<sku>`).
- Judge.me acepta cualquier locale canadiense como primer segmento (`/en-ca/`, `/fr-ca/`); un 404 del widget dice que la tienda quizá no usa Judge.me.
- La CLI informa por separado las fuentes no disponibles y los pasos del modelo que fallaron. Los errores se registran con traceback (DEBUG para `SourceError`, WARNING para lo demás).
- `pip install -e .` instala el comando `review-finder`; `report-*.md` está en `.gitignore`.

## Pendiente

- Corrida real con la URL de Eonfit (cuando haya red).
- Tarea 12, Amazon: Chrome dedicado (`~/.review-finder/chrome-profile`) con login manual de Jimmy; si aparece un CAPTCHA, parar. Después actualizar README y este archivo.
- Reddit: la API oficial requiere crear una app de Reddit (credenciales de Jimmy).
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
