# python-review-finder: diseño v1 (borrador para aprobación)

Estado: este es el diseño original (2026-12-07). Ya está implementado y creció (Amazon con navegador dedicado, más widgets de Shopify, página HTML, Decodo, videos de YouTube); el estado vigente y las decisiones posteriores están en `docs/ESTADO.md` y en `README.md`.

## Intención
Dada la URL de un producto, juntar reviews en círculos que se abren: Quebec, luego Canadá, luego EE. UU. (solo si el producto se vende allá), y entregar un reporte en español para decidir una compra. Uso personal, un producto a la vez. Se amplía después con más tiendas, foros y comparación.

## Metas, no metas, antimetas
- Metas v1: reporte en Markdown con pros/contras, quejas recurrentes, señales de reviews falsas, enlaces a fotos de usuarios y un veredicto corto. Cada afirmación cita su fuente. Sumar una fuente nueva es sumar un archivo.
- No metas v1: comparar productos, buscar sin URL, descargar o describir fotos, modo Claude (la interfaz queda lista, no se implementa).
- Antimetas: un reporte que suene seguro pero invente (si falta evidencia, lo dice); tocar tu cuenta de Amazon sin que tú hayas hecho el login; guardar contraseñas o cookies en el repo.

## Restricciones
- Modelo local con Ollama (qwen3:14b-16k ya existe, como en python-obsidian-notes-manager). Reporte siempre en español; las citas se dejan en su idioma original con traducción al lado.
- Amazon: Chrome dedicado. Se lanza tu Chrome real con un perfil propio fuera del repo y control remoto; tú haces el login (y el 2FA) a mano una vez. Chrome no permite control remoto sobre el perfil por defecto, por eso el perfil es aparte.
- Python 3.14+ (3.15.2 instalado), sin `uv`: `venv` + `pip`.
- Los secretos y el perfil de Chrome nunca entran al repo.

## Hallazgos de la URL de prueba
`eonfitfitness.com/en-ca/...` es una tienda Shopify. La página trae JSON-LD `Product` (marca "Eonfit Fitness", muchos SKU de variantes), expone `<url>.json` y usa Judge.me para las reviews. Por eso la primera fuente es **Judge.me** (sin navegador, más estable que HTML), y Amazon se agrega después con el Chrome dedicado. Falta verificar qué devuelve Judge.me (país del autor, fotos, paginación) y si el producto está en Amazon.ca, Amazon.com y en EE. UU.

## Enfoques considerados
1. Script con modelo local, todo fijo. Barato y predecible, poco flexible.
2. Claude como agente con navegador. Flexible, caro por producto, no es un programa que corras solo.
3. **Híbrido (elegido por ti).** Código determinista para buscar y orquestar; el modelo solo resume. Fuentes como clases intercambiables.

## ¿PydanticAI?
Sí, solo para lo que el modelo hace de verdad: resumir las reviews de un círculo y emitir un veredicto con salida tipada (`Agent` con `output_type`), igual que en python-obsidian-notes-manager. No se usa un agente para orquestar: el orden de los círculos y las fuentes es código normal, porque es predecible, testeable y no gasta tokens. Ollama entra por su API compatible con OpenAI, así que cambiar a Claude después es cambiar el modelo, no el código.

## Estructura (patrón de los otros repos: `app/`, `tests/`, `requirements*.txt`)
```
python-review-finder/
  app/
    cli.py             # Typer: `review-finder run <url>`
    config.py          # Settings (pydantic-settings): modelo, rutas, círculos, subreddits
    models.py          # Product, Review, Circle, SourceResult, CircleSummary, Report
    orchestrator.py    # ReviewFinder: recorre los círculos, usa caché, arma el reporte
    product.py         # ProductIdentifier: URL -> Product (JSON-LD, Shopify .json, respaldo con el modelo)
    cache.py           # FileCache por producto y círculo
    sources/
      base.py          # ReviewSource (ABC): supports(product, circle) / fetch(product, circle)
      judgeme.py       # Judge.me (v1)
      reddit.py        # JSON público de Reddit (v1)
      amazon.py        # Amazon con Chrome dedicado (v1)
      registry.py      # qué fuentes corren en cada círculo
    browser.py         # ChromeSession: lanza/conecta Chrome por CDP con el perfil dedicado
    summarizer.py      # Summarizer: Agent de PydanticAI, salida tipada
    report.py          # MarkdownReport: renderiza el reporte
  tests/               # fixtures guardadas por fuente, sin internet
  docs/design.md
  pyproject.toml  requirements.txt  requirements-dev.txt  README.md  LICENSE  .gitignore
  .github/workflows/ci.yml   # igual que python-banner
```

## Estándares de Python
- Type hints en todo, `mypy` en modo estricto; `ruff` para lint y formato; `pytest`.
- Clases pequeñas con una responsabilidad; modelos con Pydantic; dependencias inyectadas (el modelo, el navegador y el HTTP se pasan por constructor, así los tests usan dobles).
- Sin estado global, sin secretos en código; errores propios (`SourceError`, `ProductNotFound`) y una fuente que falla no tumba el reporte: queda anotada como "no disponible".
- Dependencias: `pydantic-ai-slim[openai]`, `playwright`, `httpx`, `typer`, `pydantic-settings`; dev: `pytest`, `ruff`, `mypy`.

## Círculos
Un círculo es un conjunto de (fuente, mercado). Quebec: Judge.me/tiendas .ca filtrando reviews en francés o con ubicación de Quebec si la fuente la da, más r/Quebec, r/montreal y r/QuebecLibre. Canadá: tiendas .ca sin filtro más Reddit canadiense. EE. UU.: solo si el producto aparece allá (por UPC, modelo o SKU) y se vende en tiendas .com. Cada círculo se resume por separado y el reporte marca contradicciones entre círculos.

## Mis decisiones menores (corrígelas)
- Documentos y código del proyecto en inglés como en los otros repos; solo el reporte y el chat en español.
- Caché en `~/.review-finder/cache`, perfil de Chrome en `~/.review-finder/chrome-profile`, ambos fuera del repo.
- Reddit: JSON público primero; si bloquea, API oficial.
- Walmart, Canadian Tire y Best Buy entran después de Judge.me, Reddit y Amazon.
- Git: repo local con `git init`, `user.email` = `zinuhe@users.noreply.github.com`, remoto `git@github-personal:zinuhe/python-review-finder.git`. Crear el repo en GitHub lo haces tú (por SSH no se puede), y no hago commits hasta que los pidas.

## Riesgos
- Amazon cambia el HTML o limita la cuenta: selectores aislados en `sources/amazon.py`, ritmo bajo. Automatizar tu cuenta puede ir contra sus términos; la decisión es tuya.
- Un 14B local puede resumir mal reviews largas o mezcladas: resumen por círculo, con cita obligatoria validada en código (como el validador de fuentes del otro repo).
- Las reviews falsas son una señal, no un veredicto.

## Fuera del documento, para después
Plan de implementación paso a paso (se escribe al aprobar este diseño).
