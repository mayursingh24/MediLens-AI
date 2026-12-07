/**
 * MediLens AI 2.0 — Global Interface Utilities
 * Calm archival ledger theme, large-print accessibility toggle, speech synthesis, and language switcher.
 */

function showToast(message, type = "info") {
  let container = document.getElementById("toast-container");
  if (!container) {
    container = document.createElement("div");
    container.id = "toast-container";
    document.body.appendChild(container);
  }

  const toast = document.createElement("div");
  toast.className = `toast alert alert-${type}`;
  toast.style.cssText = "min-width: 260px; max-width: 380px; box-shadow: 0 4px 14px rgba(0,0,0,0.08);";
  toast.innerText = message;

  container.appendChild(toast);
  setTimeout(() => {
    toast.style.opacity = "0";
    toast.style.transition = "opacity 0.25s cubic-bezier(0.22, 1, 0.36, 1)";
    setTimeout(() => toast.remove(), 260);
  }, 4000);
}

// Large-Print Elderly Accessibility Mode Toggle
function initLargePrintToggle() {
  const btn = document.getElementById("large-print-toggle-btn");
  const isLarge = localStorage.getItem("medilens_large_print") === "1";
  if (isLarge) {
    document.documentElement.classList.add("large-print");
    if (btn) btn.classList.add("active");
  }

  if (btn) {
    btn.addEventListener("click", () => {
      const enabled = document.documentElement.classList.toggle("large-print");
      localStorage.setItem("medilens_large_print", enabled ? "1" : "0");
      btn.classList.toggle("active", enabled);
      showToast(enabled ? "Large print mode enabled" : "Standard typography restored", "info");
    });
  }
}

// Language Switcher Handler
function initLanguageSelector() {
  const langSelect = document.getElementById("global-lang-select");
  if (langSelect) {
    langSelect.addEventListener("change", async (e) => {
      const lang = e.target.value;
      try {
        await fetch("/api/auth/language", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ language: lang }),
        });
        showToast(`Language updated to ${lang.toUpperCase()}`, "success");
      } catch (err) {
        console.error("Language update error:", err);
      }
    });
  }
}

// Accessible Web Speech Synthesis (for verified instructions only)
function speakText(text, lang = "en") {
  if (!("speechSynthesis" in window)) {
    showToast("Audio playback is not supported in this browser.", "warning");
    return;
  }
  window.speechSynthesis.cancel();
  const utterance = new SpeechSynthesisUtterance(text);
  utterance.lang = lang === "hi" ? "hi-IN" : "en-IN";
  utterance.rate = 0.92;
  window.speechSynthesis.speak(utterance);
}

document.addEventListener("DOMContentLoaded", () => {
  initLargePrintToggle();
  initLanguageSelector();
});
