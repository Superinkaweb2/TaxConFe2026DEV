"use client";

import { useCallback, useEffect, useState, useTransition } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";

import { BrandText } from "@/components/BrandText";
import { LogoutButton } from "@/components/LogoutButton";
import { apiFetch } from "@/lib/api";
import { clearToken, getToken } from "@/lib/auth";

type UsuarioAdmin = {
  id: string;
  email: string;
  nombre: string;
  activo: boolean;
  es_admin_ff: boolean;
  es_superadmin: boolean;
};

export default function SuperadminPage() {
  const router = useRouter();
  const [usuarios, setUsuarios] = useState<UsuarioAdmin[]>([]);
  const [cargando, setCargando] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [procesando, setProcesando] = useState<string | null>(null);
  const [, startTransition] = useTransition();

  const cargar = useCallback(async () => {
    const token = getToken();
    if (!token) {
      router.replace("/login");
      return;
    }
    setError(null);
    try {
      const response = await apiFetch("/superadmin/usuarios", {
        headers: { Authorization: `Bearer ${token}` },
      });
      if (response.status === 401) {
        clearToken();
        router.replace("/login");
        return;
      }
      if (response.status === 403) throw new Error("forbidden");
      if (!response.ok) throw new Error("api");
      const body = (await response.json()) as UsuarioAdmin[];
      setUsuarios(body);
    } catch {
      setError("No se pudieron cargar usuarios. Requiere rol superadmin.");
    } finally {
      setCargando(false);
    }
  }, [router]);

  useEffect(() => {
    startTransition(() => {
      void cargar();
    });
  }, [cargar, startTransition]);

  async function actualizar(id: string, cambios: Partial<UsuarioAdmin>) {
    const token = getToken();
    if (!token) {
      router.replace("/login");
      return;
    }
    setProcesando(id);
    setError(null);
    try {
      const response = await apiFetch(`/superadmin/usuarios/${id}`, {
        method: "PATCH",
        headers: {
          Authorization: `Bearer ${token}`,
          "Content-Type": "application/json",
        },
        body: JSON.stringify(cambios),
      });
      if (response.status === 401) {
        clearToken();
        router.replace("/login");
        return;
      }
      if (!response.ok) {
        const body = (await response.json().catch(() => null)) as
          | { detail?: string }
          | null;
        throw new Error(body?.detail ?? "No se pudo actualizar.");
      }
      const actualizado = (await response.json()) as UsuarioAdmin;
      setUsuarios((previos) =>
        previos.map((usuario) => (usuario.id === id ? actualizado : usuario)),
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : "No se pudo actualizar.");
    } finally {
      setProcesando(null);
    }
  }

  return (
    <main className="mx-auto min-h-screen w-full max-w-6xl px-4 py-8 sm:px-6">
      <header className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <Link href="/empresas" className="text-sm text-zinc-600 hover:underline">
            ← Mis empresas
          </Link>
          <h1 className="mt-3 text-2xl font-semibold">
            <BrandText /> · Superadmin
          </h1>
          <p className="mt-1 text-sm text-zinc-600">
            Gestionar permisos de administradores. No se muestran contraseñas ni secretos.
          </p>
        </div>
        <LogoutButton />
      </header>

      {error ? (
        <p role="alert" className="mt-5 rounded-lg bg-red-50 p-3 text-sm text-red-700">
          {error}
        </p>
      ) : null}
      {cargando ? <p className="mt-6">Cargando...</p> : null}

      <div className="mt-6 overflow-x-auto rounded-xl border bg-white">
        <table className="w-full min-w-[760px] text-left text-sm">
          <thead className="border-b bg-zinc-50">
            <tr>
              <th className="p-3">Usuario</th>
              <th className="p-3">Activo</th>
              <th className="p-3">Admin FF</th>
              <th className="p-3">Superadmin</th>
            </tr>
          </thead>
          <tbody>
            {usuarios.map((usuario) => (
              <tr key={usuario.id} className="border-b last:border-0">
                <td className="p-3">
                  <p className="font-medium">{usuario.email}</p>
                  <p className="text-xs text-zinc-500">{usuario.nombre}</p>
                </td>
                <td className="p-3">
                  <input
                    type="checkbox"
                    checked={usuario.activo}
                    disabled={procesando === usuario.id}
                    onChange={(event) =>
                      void actualizar(usuario.id, { activo: event.target.checked })
                    }
                  />
                </td>
                <td className="p-3">
                  <input
                    type="checkbox"
                    checked={usuario.es_admin_ff}
                    disabled={procesando === usuario.id}
                    onChange={(event) =>
                      void actualizar(usuario.id, {
                        es_admin_ff: event.target.checked,
                      })
                    }
                  />
                </td>
                <td className="p-3">
                  <input
                    type="checkbox"
                    checked={usuario.es_superadmin}
                    disabled={procesando === usuario.id}
                    onChange={(event) =>
                      void actualizar(usuario.id, {
                        es_superadmin: event.target.checked,
                      })
                    }
                  />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </main>
  );
}
