// Carregado de forma síncrona no <head> para aplicar o tema antes da primeira pintura (sem "piscar").
// Ordem: preferência salva na conta (servidor) > escolha salva neste navegador > preferência do aparelho.
(function () {
  var d = document.documentElement, server = d.getAttribute("data-theme-server"), saved = null;
  try { saved = localStorage.getItem("adhub:theme"); } catch (e) { /* armazenamento bloqueado */ }
  var theme = server || saved || (window.matchMedia && window.matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark");
  if (theme !== "light" && theme !== "dark") theme = "dark";
  d.setAttribute("data-theme", theme);
  try { localStorage.setItem("adhub:theme", theme); } catch (e) { /* sem persistência local */ }
})();
