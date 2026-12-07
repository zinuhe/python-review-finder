# Página HTML del reporte: diseño corto

Estado: aprobado por Jimmy (2026-12-07), sin pruebas en v1.

## Intención
Ver los resultados de `review-finder run` en una página web en lugar de un Markdown de ~430 líneas. Jimmy quiere empezar por lo básico y después ir agregando funciones a la página (filtros, búsqueda, etc.), así que la primera versión tiene que dejar ese crecimiento barato.

## Metas, no metas, antimetas
- Meta v1: una página que muestra lo mismo que el Markdown (veredicto, resumen por círculo, todas las reseñas agrupadas en Positivas, Mixtas, Negativas y Posibles falsas, fuentes no disponibles, cómo se identificó el producto) y que se lee cómodo.
- No metas v1: filtros, búsqueda, ordenar, ver varios productos, servidor. Vienen después, sobre la misma base.
- Antimetas: que una reseña pueda meter HTML o JS en la página; depender de React, de un build o de internet para abrirla; que el HTML y el Markdown digan cosas distintas (números de reseña distintos, grupos distintos).

## Restricciones
- HTML, CSS y JavaScript sin frameworks ni dependencias.
- Un solo archivo `.html` autocontenido: se abre con doble clic, sin servidor ni red.
- Mismos números de reseña y mismos grupos que el Markdown.

## Enfoques considerados
1. Python escribe el HTML completo (como hoy el Markdown). Simple, pero cada función nueva obliga a rehacer el HTML generado o a leerlo de vuelta con JS.
2. **Elegido por Jimmy:** Python mete los datos en la página como JSON y un JS sencillo arma la vista. Lo básico cuesta casi lo mismo que en 1, y las funciones futuras son solo JS sobre los mismos datos.
3. Servidor local (`review-finder serve`) con todos los reportes. Para cuando haga falta ver varios productos; 2 no lo impide.

## Cómo funciona
- **Datos del reporte, una sola vez.** La agrupación y numeración que hoy hace `app/report.py` (`_Listing`) pasa a una función que arma un modelo de vista: producto, veredicto, contradicciones, no disponibles, identificación, círculos (conteos, afirmaciones con sus números, señales, fallido/vacío) y la lista de reseñas (número, grupo, estrellas, fecha, fuente, círculos, ubicación, verificada, origen en palabras, título, texto, fotos, enlace propio, motivos). El Markdown y el HTML se generan desde ese mismo modelo, así no pueden divergir.
- **`app/html_report.py`** (`HtmlReport.render(report, reviews) -> str`): escribe una plantilla HTML con el CSS y el JS en línea y los datos en `<script type="application/json" id="report-data">`. El JSON se escapa para que ningún texto pueda cerrar la etiqueta (`<` → `<`).
- **`app/web/report.js` y `app/web/report.css`**: archivos reales del repo (editables y revisables como código), que Python lee con `importlib.resources` y mete en la página. Se declaran como datos del paquete en `pyproject.toml`.
- **El JS** lee el JSON y arma la página con `document.createElement` y `textContent`; nunca `innerHTML` con datos. Los enlaces solo llegan desde Python si son http(s) (igual que en el Markdown).
- **Vista v1:** cabecera con el producto y su enlace; veredicto; una tarjeta por círculo con la línea de conteos y las afirmaciones, cuyos números son enlaces que bajan a la reseña (`#r12`); señales de reseñas falsas; luego "Todas las reseñas" con cada grupo plegable (`<details>`, abiertos al inicio), cada reseña con sus datos, el texto completo y los enlaces a fotos; al final fuentes no disponibles e identificación. Estilo sobrio, legible en claro y oscuro (`prefers-color-scheme`).
- **CLI:** `run` escribe los dos archivos, `report-<clave>.md` y `report-<clave>.html`, uno al lado del otro (con `--out x.md`, el HTML es `x.html`). Mensaje final con las dos rutas.

## Pruebas
- Decisión de Jimmy: la página v1 va **sin pruebas nuevas**; se agregan después. Las pruebas existentes (Markdown incluido) siguen pasando.
- La página real se revisa en el navegador con el reporte de Eonfit.

## Decisiones mías (corrígelas)
- Escribir siempre los dos formatos, sin opción para elegir: el Markdown sigue sirviendo para Obsidian y la nota.
- Fotos como enlaces, no miniaturas (decisión original "Solo enlaces"); miniaturas pueden ser una iteración.
