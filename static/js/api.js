// Cliente HTTP: envia o token CSRF em requisições mutáveis e padroniza erros.
export class ApiError extends Error {
  constructor(message, status, body) { super(message); this.status = status; this.body = body; }
}

// Endereço base da API, definido em UM lugar: a variável API_BASE_URL do servidor, publicada na
// meta tag "api-base". Vazio (padrão) = mesmo domínio da página, que é o caso com o frontend em proxy.
export const API_BASE = (document.querySelector('meta[name="api-base"]')?.content || "").replace(/\/$/, "");

export function apiUrl(path) {
  return path.startsWith("/api/") ? API_BASE + path : path;
}

export async function api(url, options = {}) {
  url = apiUrl(url);
  const token = document.querySelector('meta[name="csrf-token"]')?.content;
  const headers = { Accept: "application/json", ...(options.headers || {}) };
  if (options.method && options.method !== "GET") headers["X-CSRFToken"] = token;
  // O servidor decide o workspace; este cabeçalho só confere se a tela ainda mostra o mesmo.
  const ws = document.querySelector('meta[name="workspace-id"]')?.content;
  if (ws) headers["X-Workspace-Id"] = ws;
  let res;
  try {
    res = await fetch(url, { credentials: API_BASE ? "include" : "same-origin", ...options, headers });
  } catch {
    throw new ApiError("Sem conexão com o servidor. Verifique a rede e tente de novo.", 0, null);
  }
  if (res.status === 401) { window.location.href = "/login?motivo=sessao&next=" + encodeURIComponent(location.pathname + location.search); }
  const body = await res.json().catch(() => ({}));
  if (res.status === 409 && body.code === "workspace_changed") {
    // A página recarrega já no outro workspace: quem mostra o aviso é o app.js, depois de recarregar.
    try { sessionStorage.setItem("adhub:ws-changed", options.method && options.method !== "GET" ? "write" : "read"); } catch { /* sem aviso */ }
    window.location.reload();
    throw new ApiError(body.error, 409, body);
  }
  const starting = [502, 503, 504].includes(res.status) ? "O servidor está iniciando. Tente em um minuto." : null;
  if (!res.ok) throw new ApiError(body.error || starting || `Algo deu errado no servidor (erro ${res.status}).`, res.status, body);
  return body;
}
