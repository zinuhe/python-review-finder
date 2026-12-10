// Builds the report page from the JSON in #report-data.
// Every text goes in with textContent: nothing from the data is ever parsed as HTML.
"use strict";

(function () {
  const data = JSON.parse(document.getElementById("report-data").textContent);
  const app = document.getElementById("app");
  const MAX_REFS = 6;

  // el("p", {className: "x"}, "text", child, ...) -> element; strings become text nodes.
  function el(tag, props, ...children) {
    const node = document.createElement(tag);
    Object.assign(node, props || {});
    for (const child of children) {
      if (child === null || child === undefined || child === false) continue;
      node.append(typeof child === "string" ? document.createTextNode(child) : child);
    }
    return node;
  }

  // Python only sends http(s) links; checked again here so no other scheme becomes a link.
  function link(url, text) {
    if (!/^https?:\/\//i.test(url || "")) return document.createTextNode(text);
    return el("a", { href: url, target: "_blank", rel: "noopener noreferrer" }, text);
  }

  function section(title, ...children) {
    return el("section", { className: "card" }, el("h2", {}, title), ...children);
  }

  function list(items, render) {
    return el("ul", {}, ...items.map((item) => el("li", {}, ...[].concat(render(item)))));
  }

  // A claim's citations: links to the reviews, the first MAX_REFS shown, the rest on demand.
  function refs(claim) {
    const span = el("span", { className: "refs" });
    const links = claim.refs.map((n) => el("a", { href: "#r" + n, className: "ref" }, String(n)));
    const unknown = claim.unknown.map((id) => el("code", {}, id));
    const all = links.concat(unknown);
    const shown = all.slice(0, MAX_REFS);
    const hidden = all.slice(MAX_REFS);
    shown.forEach((node, i) => span.append(i ? ", " : "", node));
    if (hidden.length) {
      const rest = el("span", { hidden: true });
      hidden.forEach((node) => rest.append(", ", node));
      const more = el("button", { type: "button", className: "more" }, `y ${hidden.length} más`);
      more.addEventListener("click", () => {
        rest.hidden = false;
        more.remove();
      });
      span.append(" ", more, rest);
    }
    return el("span", {}, " (", span, ")");
  }

  // A thumbnail that opens the real photo; `label` is drawn over it (e.g. the review number).
  function thumb(photo, alt, label) {
    const a = link(photo.full, "");
    if (a.nodeType !== Node.ELEMENT_NODE) return a;
    a.className = "thumb";
    a.title = alt;
    a.append(el("img", { src: photo.thumb, alt: alt, loading: "lazy", referrerPolicy: "no-referrer" }));
    if (label) a.append(el("span", { className: "thumb-label" }, label));
    return a;
  }

  // A row of thumbnails: the first `max` shown, the rest behind a "ver las N" button.
  function gallery(items, render, max, className) {
    const box = el("div", { className: "gallery " + (className || "") });
    items.forEach((item, i) => {
      const node = render(item, i);
      if (i >= max) node.hidden = true;
      box.append(node);
    });
    if (items.length > max) {
      const more = el("button", { type: "button", className: "more" }, `ver las ${items.length}`);
      more.addEventListener("click", () => {
        box.querySelectorAll("[hidden]").forEach((node) => (node.hidden = false));
        more.remove();
      });
      box.append(more);
    }
    return box;
  }

  function header() {
    const p = data.product;
    const head = el(
      "header",
      {},
      el("p", { className: "product-link" }, link(p.url, p.url_text)),
      el("h1", {}, p.title),
    );
    if (p.images.length) {
      head.append(gallery(p.images, (img, i) => thumb(img, `Foto ${i + 1} del producto`), 8, "product-photos"));
    }
    return head;
  }

  function features() {
    const p = data.product;
    if (!p.brand && !p.options.length && !p.variants.length && !p.description.length && !p.specs.length) {
      return null;
    }
    const card = section("Características");
    const facts = [];
    if (p.brand) facts.push(["Marca", p.brand]);
    p.options.forEach(([name, values]) => facts.push([name, values.join(", ")]));
    p.specs.forEach(([name, value]) => facts.push([name, value]));
    if (facts.length) {
      card.append(el("dl", { className: "facts" }, ...facts.flatMap(([k, v]) => [el("dt", {}, k), el("dd", {}, v)])));
    }
    if (p.variants.length) {
      // Amazon gives no price per variant: then the column is left out.
      const priced = p.variants.some((v) => v[1]);
      const pick = (cells) => (priced ? cells : [cells[0], cells[2]]);
      const row = (cells, tag) => el("tr", {}, ...pick(cells).map((c) => el(tag, {}, c || "—")));
      card.append(
        el("h3", {}, `Variantes (${p.variants.length})`),
        el(
          "div",
          { className: "table-wrap" },
          el(
            "table",
            { className: "variants" },
            el("thead", {}, row(["Variante", "Precio", p.code_label], "th")),
            el("tbody", {}, ...p.variants.map((v) => row(v, "td"))),
          ),
        ),
      );
    }
    if (p.description.length) {
      card.append(
        el("h3", {}, p.code_label === "ASIN" ? "Sobre este producto" : "Descripción de la tienda"),
        el("div", { className: "description" }, ...p.description.map((t) => el("p", {}, t))),
      );
    }
    return card;
  }

  function reviewPhotos() {
    const photos = data.groups.flatMap((g) =>
      g.reviews.flatMap((r) => r.photos.map((photo) => ({ photo, number: r.number }))),
    );
    photos.sort((a, b) => a.number - b.number);
    if (!photos.length) return null;
    return section(
      "Fotos de las reseñas",
      el("p", { className: "hint" }, `${photos.length} fotos. El número es el de la reseña; la foto se abre en tamaño real.`),
      gallery(photos, (p) => thumb(p.photo, `Foto de la reseña ${p.number}`, String(p.number)), Infinity, "review-gallery"),
    );
  }

  function circle(c) {
    const card = section(c.name);
    if (c.counts) card.append(el("p", { className: "counts" }, c.counts));
    if (c.state === "failed") {
      card.append(
        el(
          "p",
          { className: "notice" },
          `Se encontraron ${c.evidence_count} reseñas, pero no se pudo generar el resumen ` +
            "(ver Fuentes no disponibles).",
        ),
      );
      return card;
    }
    if (c.state === "empty") {
      card.append(el("p", { className: "notice" }, "Sin evidencia encontrada."));
      return card;
    }
    for (const s of c.sections) {
      card.append(
        el("h3", {}, s.label),
        list(s.claims, (claim) => [claim.text, refs(claim)]),
      );
    }
    if (c.fake_signals.length) {
      card.append(
        el("h3", {}, "Señales de reseñas falsas"),
        list(c.fake_signals, (s) => s),
      );
    }
    return card;
  }

  function review(r) {
    const meta = [
      r.rating || "sin puntuación",
      r.date || "sin fecha",
      r.source,
      r.circles.join(", "),
      r.location ? "desde " + r.location : null,
      r.verified ? "compra verificada" : null,
      r.origin,
    ].filter(Boolean);
    const article = el(
      "article",
      { id: "r" + r.number, className: "review" },
      el("p", { className: "meta" }, el("span", { className: "number" }, r.number + "."), " ", meta.join(" · ")),
    );
    const quote = el("blockquote", {});
    if (r.title) quote.append(el("p", { className: "title" }, r.title));
    r.paragraphs.forEach((text) => quote.append(el("p", {}, text)));
    article.append(quote);
    if (r.reasons.length) {
      article.append(el("p", { className: "reason" }, "Motivo: " + r.reasons.join("; ") + "."));
    }
    if (r.photos.length) {
      const box = el("div", { className: "gallery small" });
      r.photos.forEach((photo, i) => box.append(thumb(photo, `Foto ${i + 1} de la reseña ${r.number}`)));
      article.append(box);
    }
    if (r.link) article.append(el("p", { className: "links" }, link(r.link, "Enlace")));
    return article;
  }

  function reviews() {
    if (!data.groups.length) return null;
    const card = section(
      "Todas las reseñas",
      el(
        "p",
        { className: "hint" },
        "Agrupadas por estrellas; las posibles falsas van aparte. Los números son los que " +
          "citan los resúmenes.",
      ),
    );
    for (const g of data.groups) {
      card.append(
        el(
          "details",
          { open: true, className: "group group-" + g.key },
          el("summary", {}, `${g.heading} · ${g.reviews.length}`),
          ...g.reviews.map(review),
        ),
      );
    }
    return card;
  }

  // Related videos (links only; they are not reviews).
  function videos() {
    if (!data.videos || !data.videos.length) return null;
    return section(
      "Videos relacionados",
      el("p", { className: "hint" }, "Enlaces a videos sobre el producto; no cuentan como reseñas."),
      list(data.videos, (v) => [link(v.url, v.title), " · " + v.meta.join(" · ")]),
    );
  }

  function footer() {
    const p = data.product;
    const parts = [];
    if (data.contradictions.length) {
      parts.push(section("Contradicciones entre círculos", list(data.contradictions, (t) => t)));
    }
    if (data.unavailable.length) {
      parts.push(section("Fuentes no disponibles", list(data.unavailable, (t) => t)));
    }
    parts.push(
      section(
        "Cómo se identificó el producto",
        el("p", {}, p.identified_by),
        p.identifiers.length ? list(p.identifiers, ([k, v]) => `${k}: ${v}`) : null,
        p.pages.length ? el("p", {}, "Encontrado por marca y modelo en:") : null,
        p.pages.length ? list(p.pages, ([source, url]) => [`${source}: `, link(url, url)]) : null,
      ),
    );
    return parts;
  }

  // A citation inside a closed group: open the group so the review can be shown.
  document.addEventListener("click", (event) => {
    const a = event.target.closest && event.target.closest("a.ref");
    if (!a) return;
    const target = document.getElementById(a.getAttribute("href").slice(1));
    const group = target && target.closest("details");
    if (group) group.open = true;
  });

  app.replaceChildren(
    ...[
      header(),
      features(),
      section("Veredicto", el("p", { className: "verdict" }, data.verdict)),
      ...data.circles.map(circle),
      ...footer(),
      reviews(),
      reviewPhotos(),
      videos(),
    ].filter(Boolean),
  );
})();
