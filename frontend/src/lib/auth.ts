import { apiFetch } from "@/lib/api";

export const TOKEN_STORAGE_KEY = "chullpi_token";

type EmpresaAcceso = {
  id: string;
};

export function getToken(): string | null {
  if (typeof window === "undefined") return null;
  return window.localStorage.getItem(TOKEN_STORAGE_KEY);
}

export function setToken(token: string): void {
  window.localStorage.setItem(TOKEN_STORAGE_KEY, token);
}

export function clearToken(): void {
  window.localStorage.removeItem(TOKEN_STORAGE_KEY);
}

export async function destinoTrasLogin(token: string): Promise<string> {
  try {
    const response = await apiFetch("/empresas", {
      headers: { Authorization: `Bearer ${token}` },
    });
    if (!response.ok) return "/empresas";
    const empresas = (await response.json()) as EmpresaAcceso[];
    if (empresas.length === 1) return `/empresas/${empresas[0].id}`;
  } catch {
    // Si falla la consulta, la lista de empresas sigue siendo un destino seguro.
  }
  return "/empresas";
}
