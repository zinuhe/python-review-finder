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

  function header() {
    const p = data.product;
    return el(
      "header",
      {},
      el("h1", {}, p.title),
      el("p", { className: "product-link" }, link(p.url, p.url_text)),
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
    const links = [];
    r.photos.forEach((url, i) => links.push(link(url, "Foto " + (i + 1))));
    if (r.link) links.push(link(r.link, "Enlace"));
    if (links.length) {
      const p = el("p", { className: "links" });
      links.forEach((node, i) => p.append(i ? " · " : "", node));
      article.append(p);
    }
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
    header(),
    section("Veredicto", el("p", { className: "verdict" }, data.verdict)),
    ...data.circles.map(circle),
    ...footer(),
    reviews() || document.createTextNode(""),
  );
})();
