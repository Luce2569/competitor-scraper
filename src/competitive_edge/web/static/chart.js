// Price history: one series (price paid), as a step line, because a price holds
// until the next reading. Days on sale are shaded. A crosshair snaps to the
// nearest reading and a tooltip shows its values. The table under the chart
// lists every value, so nothing depends on hovering.
(function () {
  const root = document.getElementById("price-chart");
  const dataEl = document.getElementById("price-data");
  if (!root || !dataEl) return;
  const points = JSON.parse(dataEl.textContent)
    .filter((d) => d.price !== null)
    .map((d) => ({ ...d, date: new Date(d.t) }));
  if (points.length < 2) return;

  const NS = "http://www.w3.org/2000/svg";
  const el = (name, attrs, parent) => {
    const node = document.createElementNS(NS, name);
    for (const [k, v] of Object.entries(attrs || {})) node.setAttribute(k, v);
    if (parent) parent.appendChild(node);
    return node;
  };
  const money = (v) => "$" + v.toFixed(2);
  const day = (d) => d.toLocaleDateString("en-AU", { day: "numeric", month: "short" });

  function draw() {
    root.replaceChildren();
    const W = root.clientWidth, H = root.clientHeight;
    const m = { top: 12, right: 16, bottom: 28, left: 56 };
    const w = W - m.left - m.right, h = H - m.top - m.bottom;

    const t0 = points[0].date.getTime(), t1 = points[points.length - 1].date.getTime();
    const prices = points.map((p) => p.price);
    let lo = Math.min(...prices), hi = Math.max(...prices);
    const pad = Math.max((hi - lo) * 0.15, hi * 0.05, 0.5);
    lo = Math.max(0, lo - pad); hi = hi + pad;
    const x = (t) => m.left + ((t - t0) / Math.max(t1 - t0, 1)) * w;
    const y = (v) => m.top + (1 - (v - lo) / (hi - lo)) * h;

    const svg = el("svg", { viewBox: `0 0 ${W} ${H}` }, root);

    // Sale bands: from a sale reading until the next reading.
    points.forEach((p, i) => {
      if (!p.sale) return;
      const xEnd = i + 1 < points.length ? x(points[i + 1].date.getTime()) : x(t1);
      el("rect", { class: "band", x: x(p.date.getTime()), y: m.top, width: Math.max(xEnd - x(p.date.getTime()), 3), height: h }, svg);
    });

    // Recessive grid and y ticks (4 steps).
    const grid = el("g", { class: "grid" }, svg), axis = el("g", { class: "axis" }, svg);
    for (let i = 0; i <= 3; i++) {
      const v = lo + ((hi - lo) * i) / 3, yy = y(v);
      el("line", { x1: m.left, x2: W - m.right, y1: yy, y2: yy }, grid);
      const label = el("text", { x: m.left - 8, y: yy + 4, "text-anchor": "end" }, axis);
      label.textContent = money(v);
    }
    // X labels: first, middle, last reading.
    [0, Math.floor((points.length - 1) / 2), points.length - 1]
      .filter((v, i, a) => a.indexOf(v) === i)
      .forEach((i, k, arr) => {
        const anchor = k === 0 ? "start" : k === arr.length - 1 ? "end" : "middle";
        const label = el("text", { x: x(points[i].date.getTime()), y: H - 8, "text-anchor": anchor }, axis);
        label.textContent = day(points[i].date);
      });

    // Step line.
    let d = `M${x(t0)},${y(points[0].price)}`;
    for (let i = 1; i < points.length; i++) {
      const xx = x(points[i].date.getTime());
      d += ` H${xx} V${y(points[i].price)}`;
    }
    // Soft fill under the line, fading to nothing at the baseline.
    const defs = el("defs", {}, svg);
    const grad = el("linearGradient", { id: "price-fill", x1: 0, y1: 0, x2: 0, y2: 1 }, defs);
    el("stop", { offset: "0%", style: "stop-color: var(--series-1); stop-opacity: .28" }, grad);
    el("stop", { offset: "100%", style: "stop-color: var(--series-1); stop-opacity: 0" }, grad);
    el("path", { class: "area", d: `${d} V${m.top + h} H${x(t0)} Z`, fill: "url(#price-fill)" }, svg);
    el("path", { class: "line", d }, svg);

    // Hover: crosshair snaps to the nearest reading.
    const cross = el("line", { class: "crosshair", y1: m.top, y2: m.top + h, visibility: "hidden" }, svg);
    const dot = el("circle", { class: "dot", r: 5, visibility: "hidden" }, svg);
    const tip = document.createElement("div");
    tip.className = "tooltip";
    tip.hidden = true;
    root.appendChild(tip);

    const show = (i) => {
      const p = points[i], px = x(p.date.getTime()), py = y(p.price);
      cross.setAttribute("x1", px); cross.setAttribute("x2", px); cross.setAttribute("visibility", "visible");
      dot.setAttribute("cx", px); dot.setAttribute("cy", py); dot.setAttribute("visibility", "visible");
      tip.replaceChildren();
      const strong = document.createElement("strong");
      strong.textContent = money(p.price);
      const note = document.createElement("span");
      const bits = [day(p.date)];
      if (p.sale && p.regular) bits.push("on sale, was " + money(p.regular));
      if (p.stock === "out_of_stock") bits.push("out of stock");
      note.textContent = bits.join(" · ");
      tip.append(strong, note);
      tip.hidden = false;
      const left = Math.min(Math.max(px + 12, 0), W - tip.offsetWidth - 4);
      tip.style.left = (px + 12 + tip.offsetWidth > W ? px - tip.offsetWidth - 12 : left) + "px";
      tip.style.top = Math.max(py - tip.offsetHeight - 10, 0) + "px";
    };
    const hide = () => {
      cross.setAttribute("visibility", "hidden"); dot.setAttribute("visibility", "hidden"); tip.hidden = true;
    };
    const hit = el("rect", { x: m.left, y: m.top, width: w, height: h, fill: "transparent", tabindex: 0 }, svg);
    hit.addEventListener("pointermove", (e) => {
      const box = svg.getBoundingClientRect();
      const px = ((e.clientX - box.left) / box.width) * W;
      let best = 0;
      points.forEach((p, i) => {
        if (Math.abs(x(p.date.getTime()) - px) < Math.abs(x(points[best].date.getTime()) - px)) best = i;
      });
      show(best);
    });
    hit.addEventListener("pointerleave", hide);
    hit.addEventListener("focus", () => show(points.length - 1));
    hit.addEventListener("blur", hide);
  }

  draw();
  let timer;
  window.addEventListener("resize", () => { clearTimeout(timer); timer = setTimeout(draw, 120); });
})();
