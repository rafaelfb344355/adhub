// Telas de acesso: um clique duplo mandaria o formulário duas vezes, e a segunda resposta (conta já
// existe, link já usado) apareceria no lugar da primeira.
document.addEventListener("submit", (e) => {
  const btn = e.target.querySelector("button[type=submit]");
  if (btn) btn.disabled = true;
});
// Voltar do navegador devolve a página como estava: libera o botão.
window.addEventListener("pageshow", () => {
  for (const btn of document.querySelectorAll("button[type=submit]")) btn.disabled = false;
});
