/**
 * ====================================================================
 * MEDILENS AI — MOTION PRIMITIVES & INTERACTIVE ANIMATION SUITE
 * Implements spring-physics micro-interactions:
 * - AnimatedCardBackgroundHover: Gliding hover backdrop
 * - SegmentedControl: Sliding pill segment indicator
 * - AccordionVariant: Spring expanding accordion with rotating chevron
 * - ToolbarDynamic: Morphing dynamic floating toolbar dock
 * ====================================================================
 */

document.addEventListener("DOMContentLoaded", () => {
  initAnimatedCardBackgroundHover();
  initSegmentedControls();
  initAccordions();
  initToolbarDynamic();
});

/**
 * 1. AnimatedCardBackgroundHover
 * Smoothly glides a floating backdrop element behind whichever card is hovered
 */
function initAnimatedCardBackgroundHover() {
  const grids = document.querySelectorAll(".animated-hover-grid");

  grids.forEach((grid) => {
    let backdrop = grid.querySelector(".animated-hover-backdrop");
    if (!backdrop) {
      backdrop = document.createElement("div");
      backdrop.className = "animated-hover-backdrop";
      grid.prepend(backdrop);
    }

    const cards = grid.querySelectorAll(".animated-hover-card");

    cards.forEach((card) => {
      card.addEventListener("mouseenter", () => {
        grid.classList.add("hover-active");
        const cardRect = card.getBoundingClientRect();
        const gridRect = grid.getBoundingClientRect();

        const x = cardRect.left - gridRect.left;
        const y = cardRect.top - gridRect.top;
        const width = cardRect.width;
        const height = cardRect.height;

        backdrop.style.transform = `translate3d(${x}px, ${y}px, 0)`;
        backdrop.style.width = `${width}px`;
        backdrop.style.height = `${height}px`;
        backdrop.style.opacity = "1";
      });
    });

    grid.addEventListener("mouseleave", () => {
      grid.classList.remove("hover-active");
      backdrop.style.opacity = "0";
    });
  });
}

/**
 * 2. SegmentedControl
 * Smoothly glides an active pill indicator between segment buttons
 */
function initSegmentedControls() {
  const controls = document.querySelectorAll(".segmented-control-wrap");

  controls.forEach((wrap) => {
    let indicator = wrap.querySelector(".segmented-indicator");
    if (!indicator) {
      indicator = document.createElement("div");
      indicator.className = "segmented-indicator";
      wrap.prepend(indicator);
    }

    const buttons = wrap.querySelectorAll(".segmented-btn");
    let activeBtn = wrap.querySelector(".segmented-btn.active") || buttons[0];

    function updateIndicator(btn) {
      if (!btn) return;
      const left = btn.offsetLeft;
      const width = btn.offsetWidth;
      indicator.style.transform = `translateX(${left}px)`;
      indicator.style.width = `${width}px`;
      indicator.style.opacity = "1";
    }

    // Initial position
    setTimeout(() => updateIndicator(activeBtn), 50);

    buttons.forEach((btn) => {
      btn.addEventListener("click", () => {
        buttons.forEach((b) => b.classList.remove("active"));
        btn.classList.add("active");
        updateIndicator(btn);

        const val = btn.getAttribute("data-id") || btn.innerText.trim();
        wrap.dispatchEvent(new CustomEvent("segmentedChange", { detail: { value: val } }));
      });
    });

    window.addEventListener("resize", () => {
      const current = wrap.querySelector(".segmented-btn.active");
      if (current) updateIndicator(current);
    });
  });
}

/**
 * 3. AccordionVariant
 * Smooth spring expansion with rotating chevron
 */
function initAccordions() {
  const accordions = document.querySelectorAll(".accordion-group");

  accordions.forEach((acc) => {
    const items = acc.querySelectorAll(".accordion-item");

    items.forEach((item) => {
      const trigger = item.querySelector(".accordion-trigger");
      if (!trigger) return;

      trigger.addEventListener("click", () => {
        const isExpanded = item.classList.contains("is-expanded");

        // Optional single expand mode:
        if (acc.hasAttribute("data-single")) {
          items.forEach((other) => {
            if (other !== item) other.classList.remove("is-expanded");
          });
        }

        if (isExpanded) {
          item.classList.remove("is-expanded");
          trigger.setAttribute("aria-expanded", "false");
        } else {
          item.classList.add("is-expanded");
          trigger.setAttribute("aria-expanded", "true");
        }
      });
    });
  });
}

/**
 * 4. ToolbarDynamic
 * Morphing dynamic floating dock with search and medicine lookup
 */
function initToolbarDynamic() {
  const card = document.querySelector(".toolbar-dynamic-card");
  if (!card) return;

  const openBtn = card.querySelector(".toolbar-open-search");
  const backBtn = card.querySelector(".toolbar-back-btn");
  const input = card.querySelector(".toolbar-input");
  const resultsBox = document.querySelector(".toolbar-live-results");

  const POPULAR_MEDICINES = [
    { name: "Augmentin 625 Duo", generic: "Amoxicillin + Clavulanic Acid", brandPrice: "₹220", janPrice: "₹52", cat: "Antibiotic" },
    { name: "Pan 40", generic: "Pantoprazole 40mg", brandPrice: "₹155", janPrice: "₹30", cat: "Antacid / PPI" },
    { name: "Telma 40", generic: "Telmisartan 40mg", brandPrice: "₹140", janPrice: "₹28", cat: "Blood Pressure" },
    { name: "Glycomet GP 2", generic: "Glimepiride + Metformin", brandPrice: "₹210", janPrice: "₹45", cat: "Diabetes" },
    { name: "Dolo 650", generic: "Paracetamol 650mg", brandPrice: "₹34", janPrice: "₹11", cat: "Fever / Analgesic" },
    { name: "Atorva 20", generic: "Atorvastatin 20mg", brandPrice: "₹260", janPrice: "₹48", cat: "Cholesterol" },
    { name: "Montair LC", generic: "Montelukast + Levocetirizine", brandPrice: "₹190", janPrice: "₹38", cat: "Allergy / Asthma" }
  ];

  if (openBtn) {
    openBtn.addEventListener("click", () => {
      card.classList.add("is-open");
      if (input) {
        setTimeout(() => input.focus(), 150);
      }
    });
  }

  if (backBtn) {
    backBtn.addEventListener("click", (e) => {
      e.stopPropagation();
      closeToolbar();
    });
  }

  // Close when clicking outside
  document.addEventListener("click", (e) => {
    if (card.classList.contains("is-open") && !card.contains(e.target) && (!resultsBox || !resultsBox.contains(e.target))) {
      closeToolbar();
    }
  });

  function closeToolbar() {
    card.classList.remove("is-open");
    if (input) input.value = "";
    if (resultsBox) {
      resultsBox.classList.remove("has-results");
      resultsBox.innerHTML = "";
    }
  }

  // Live ABDM Drug Registry lookup
  if (input && resultsBox) {
    let timer = null;
    input.addEventListener("input", () => {
      const q = input.value.trim();
      if (!q) {
        resultsBox.classList.remove("has-results");
        resultsBox.innerHTML = "";
        return;
      }

      clearTimeout(timer);
      timer = setTimeout(async () => {
        try {
          const res = await fetch(`/registry/api/search?q=${encodeURIComponent(q)}`);
          const payload = await res.json();
          const matches = payload.results || [];

          if (matches.length === 0) {
            resultsBox.innerHTML = `
              <div style="padding: 0.65rem 0.85rem; font-size: 0.82rem; color: var(--text-muted);">
                No direct ABDM catalog match for "${q.replace(/[<>]/g, '')}". Confirm active ingredients on official prescription.
              </div>
            `;
            resultsBox.classList.add("has-results");
            return;
          }

          let html = "";
          matches.slice(0, 5).forEach((m) => {
            html += `
              <div class="toolbar-result-item" onclick="window.location.href='/registry?q=${encodeURIComponent(m.brand_name)}'">
                <div>
                  <strong style="color: var(--text-main);">${m.brand_name}</strong>
                  <div style="font-size: 0.74rem; color: var(--text-muted);">${m.generic_name} &bull; ${m.strength || ''}</div>
                </div>
                <div style="text-align: right;">
                  <span style="color: var(--text-main); font-weight: 600; font-family: var(--font-mono); font-size: 0.75rem;">${m.abdm_code}</span>
                  <div style="font-size: 0.7rem; color: var(--text-muted);">${m.therapeutic_class || ''}</div>
                </div>
              </div>
            `;
          });

          resultsBox.innerHTML = html;
          resultsBox.classList.add("has-results");
        } catch (err) {
          resultsBox.classList.remove("has-results");
        }
      }, 180);
    });
  }
}
