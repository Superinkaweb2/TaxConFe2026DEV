"use client";

import type { FormEvent } from "react";
import {
  Suspense,
  useCallback,
  useEffect,
  useState,
  useTransition,
} from "react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";

import { BrandText } from "@/components/BrandText";
import { LogoutButton } from "@/components/LogoutButton";
import { apiErrorMessage, apiFetch } from "@/lib/api";
import { clearToken, getToken } from "@/lib/auth";

type RolOperativo = "especialista" | "revisor" | "cliente";

type Empresa = {
  id: string;
  ruc: string;
  razon_social: string;
  roles: string[];
};

type UsuarioEmpresa = {
  id: string;
  email: string;
  nombre: string;
  activo: boolean;
  es_admin_ff: boolean;
  es_superadmin: boolean;
  rol: string;
};

const ROLES_OPERATIVOS: { valor: RolOperativo; etiqueta: string }[] = [
  { valor: "especialista", etiqueta: "Especialista" },
  { valor: "revisor", etiqueta: "Revisor" },
  { valor: "cliente", etiqueta: "Cliente" },
];

const ROL_ETIQUETA: Record<string, string> = {
  admin: "Administrador",
  especialista: "Especialista",
  revisor: "Revisor",
  cliente: "Cliente",
};

const FORMULARIO_VACIO = {
  email: "",
  nombre: "",
  rol: "cliente" as RolOperativo,
};

function esAdministrador(usuario: UsuarioEmpresa): boolean {
  return (
    usuario.rol === "admin" ||
    usuario.es_admin_ff ||
    usuario.es_superadmin
  );
}

export default function UsuariosEmpresaPage() {
  return (
    <Suspense
      fallback={
        <main className="mx-auto min-h-screen w-full max-w-4xl bg-zinc-50 px-4 py-8 sm:px-6">
          <p className="text-zinc-600">Cargando los usuarios de la empresa...</p>
        </main>
      }
    >
      <UsuariosEmpresaPanel />
    </Suspense>
  );
}

function UsuariosEmpresaPanel() {
  const params = useParams<{ id: string }>();
  const empresaId = params.id;
  const router = useRouter();

  const [empresa, setEmpresa] = useState<Empresa | null>(null);
  const [usuarios, setUsuarios] = useState<UsuarioEmpresa[]>([]);
  const [cargando, setCargando] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [aviso, setAviso] = useState<string | null>(null);
  const [formulario, setFormulario] = useState(FORMULARIO_VACIO);
  const [errorFormulario, setErrorFormulario] = useState<string | null>(null);
  const [guardando, setGuardando] = useState(false);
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
      const [respuestaEmpresa, respuestaUsuarios] = await Promise.all([
        apiFetch(`/empresas/${empresaId}`, {
          headers: { Authorization: `Bearer ${token}` },
        }),
        apiFetch(`/empresas/${empresaId}/usuarios`, {
          headers: { Authorization: `Bearer ${token}` },
        }),
      ]);
      if (respuestaEmpresa.status === 401 || respuestaUsuarios.status === 401) {
        clearToken();
        router.replace("/login");
        return;
      }
      if (
        respuestaEmpresa.status === 403 ||
        respuestaEmpresa.status === 404 ||
        respuestaUsuarios.status === 403
      ) {
        throw new Error(
          "No tienes acceso a esta empresa o no eres su administrador.",
        );
      }
      if (!respuestaEmpresa.ok || !respuestaUsuarios.ok) {
        throw new Error("No se pudieron cargar los usuarios de la empresa.");
      }
      const cuerpoEmpresa = (await respuestaEmpresa.json()) as Empresa;
      const cuerpoUsuarios =
        (await respuestaUsuarios.json()) as UsuarioEmpresa[];
      setEmpresa(cuerpoEmpresa);
      setUsuarios(cuerpoUsuarios);
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : "No se pudieron cargar los usuarios de la empresa.",
      );
    } finally {
      setCargando(false);
    }
  }, [empresaId, router]);

  useEffect(() => {
    startTransition(() => {
      void cargar();
    });
  }, [cargar, startTransition]);

  async function agregarUsuario(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const token = getToken();
    if (!token) {
      router.replace("/login");
      return;
    }
    setGuardando(true);
    setErrorFormulario(null);
    setAviso(null);
    try {
      const response = await apiFetch(`/empresas/${empresaId}/usuarios`, {
        method: "POST",
        headers: {
          Authorization: `Bearer ${token}`,
          "Content-Type": "application/json",
        },
        body: JSON.stringify({
          email: formulario.email.trim(),
          nombre: formulario.nombre.trim(),
          rol: formulario.rol,
        }),
      });
      if (response.status === 401) {
        clearToken();
        router.replace("/login");
        return;
      }
      if (!response.ok) {
        throw new Error(
          await apiErrorMessage(
            response,
            "No se pudo agregar el usuario a la empresa.",
          ),
        );
      }
      const creado = (await response.json()) as UsuarioEmpresa;
      setUsuarios((previos) =>
        [...previos, creado].sort((a, b) => a.email.localeCompare(b.email)),
      );
      setFormulario(FORMULARIO_VACIO);
      setAviso("Usuario agregado a la empresa.");
    } catch (err) {
      setErrorFormulario(
        err instanceof Error
          ? err.message
          : "No se pudo agregar el usuario a la empresa.",
      );
    } finally {
      setGuardando(false);
    }
  }

  async function cambiarRol(usuario: UsuarioEmpresa, rol: RolOperativo) {
    const token = getToken();
    if (!token) {
      router.replace("/login");
      return;
    }
    setProcesando(usuario.id);
    setError(null);
    setAviso(null);
    try {
      const response = await apiFetch(
        `/empresas/${empresaId}/usuarios/${usuario.id}`,
        {
          method: "PATCH",
          headers: {
            Authorization: `Bearer ${token}`,
            "Content-Type": "application/json",
          },
          body: JSON.stringify({ rol }),
        },
      );
      if (response.status === 401) {
        clearToken();
        router.replace("/login");
        return;
      }
      if (!response.ok) {
        throw new Error(
          await apiErrorMessage(response, "No se pudo cambiar el rol."),
        );
      }
      const actualizado = (await response.json()) as UsuarioEmpresa;
      setUsuarios((previos) =>
        previos.map((item) =>
          item.id === actualizado.id ? actualizado : item,
        ),
      );
      setAviso("Rol actualizado.");
    } catch (err) {
      setError(
        err instanceof Error ? err.message : "No se pudo cambiar el rol.",
      );
    } finally {
      setProcesando(null);
    }
  }

  async function quitarUsuario(usuario: UsuarioEmpresa) {
    const confirmado = window.confirm(
      `¿Quitar el acceso de ${usuario.email} a esta empresa? La cuenta global no se elimina.`,
    );
    if (!confirmado) return;

    const token = getToken();
    if (!token) {
      router.replace("/login");
      return;
    }
    setProcesando(usuario.id);
    setError(null);
    setAviso(null);
    try {
      const response = await apiFetch(
        `/empresas/${empresaId}/usuarios/${usuario.id}`,
        {
          method: "DELETE",
          headers: { Authorization: `Bearer ${token}` },
        },
      );
      if (response.status === 401) {
        clearToken();
        router.replace("/login");
        return;
      }
      if (!response.ok) {
        throw new Error(
          await apiErrorMessage(
            response,
            "No se pudo quitar el acceso a la empresa.",
          ),
        );
      }
      setUsuarios((previos) =>
        previos.filter((item) => item.id !== usuario.id),
      );
      setAviso("Acceso a la empresa retirado.");
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : "No se pudo quitar el acceso a la empresa.",
      );
    } finally {
      setProcesando(null);
    }
  }

  const puedeGestionar = empresa?.roles.includes("admin") ?? false;

  return (
    <main className="mx-auto min-h-screen w-full max-w-4xl bg-zinc-50 px-4 py-8 sm:px-6">
      <header className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <Link
            href={`/empresas/${empresaId}`}
            className="text-sm font-medium text-zinc-600 hover:text-zinc-950"
          >
            ← Panel de la empresa
          </Link>
          <BrandText className="mt-4 block text-xs uppercase tracking-[0.18em] text-zinc-500" />
          <h1 className="mt-2 text-2xl font-semibold tracking-tight text-zinc-950">
            Usuarios de {empresa?.razon_social ?? "la empresa"}
          </h1>
          <p className="mt-1 text-sm text-zinc-600">
            Los administradores gestionan roles operativos. Crear o modificar
            otros administradores corresponde al superadmin.
          </p>
        </div>
        <LogoutButton />
      </header>

      {error ? (
        <p role="alert" className="mt-5 rounded-lg bg-red-50 p-3 text-sm text-red-700">
          {error}
        </p>
      ) : null}
      {aviso ? (
        <p role="status" className="mt-5 rounded-lg bg-emerald-50 p-3 text-sm text-emerald-700">
          {aviso}
        </p>
      ) : null}

      {cargando ? <p className="mt-6">Cargando...</p> : null}

      {!cargando && empresa && puedeGestionar ? (
        <section className="mt-6 rounded-2xl border border-zinc-200 bg-white p-5 shadow-sm">
          <h2 className="text-base font-semibold text-zinc-950">
            Agregar usuario
          </h2>
          <p className="mt-1 text-sm text-zinc-600">
            La cuenta se crea sin contraseña. El usuario ingresará con Auth0
            usando este email verificado. Si la cuenta ya existe en otra
            empresa, el superadmin debe asignarla.
          </p>
          <form
            className="mt-4 grid gap-4 sm:grid-cols-2"
            onSubmit={agregarUsuario}
          >
            <label className="space-y-1.5 text-sm font-medium text-zinc-800">
              Email
              <input
                type="email"
                required
                autoComplete="email"
                value={formulario.email}
                onChange={(event) =>
                  setFormulario((previo) => ({
                    ...previo,
                    email: event.target.value,
                  }))
                }
                className="w-full rounded-lg border border-zinc-300 px-3 py-2 font-normal text-zinc-950 outline-none focus:border-zinc-950 focus:ring-2 focus:ring-zinc-950/10"
              />
            </label>
            <label className="space-y-1.5 text-sm font-medium text-zinc-800">
              Nombre
              <input
                type="text"
                required
                value={formulario.nombre}
                onChange={(event) =>
                  setFormulario((previo) => ({
                    ...previo,
                    nombre: event.target.value,
                  }))
                }
                className="w-full rounded-lg border border-zinc-300 px-3 py-2 font-normal text-zinc-950 outline-none focus:border-zinc-950 focus:ring-2 focus:ring-zinc-950/10"
              />
            </label>
            <label className="space-y-1.5 text-sm font-medium text-zinc-800">
              Rol
              <select
                value={formulario.rol}
                onChange={(event) =>
                  setFormulario((previo) => ({
                    ...previo,
                    rol: event.target.value as RolOperativo,
                  }))
                }
                className="w-full rounded-lg border border-zinc-300 px-3 py-2 font-normal text-zinc-950"
              >
                {ROLES_OPERATIVOS.map((rol) => (
                  <option key={rol.valor} value={rol.valor}>
                    {rol.etiqueta}
                  </option>
                ))}
              </select>
            </label>
            {errorFormulario ? (
              <p role="alert" className="text-sm text-red-600 sm:col-span-2">
                {errorFormulario}
              </p>
            ) : null}
            <div className="sm:col-span-2">
              <button
                type="submit"
                disabled={guardando}
                className="rounded-lg bg-zinc-950 px-4 py-2 text-sm font-medium text-white hover:bg-zinc-800 disabled:cursor-not-allowed disabled:opacity-60"
              >
                {guardando ? "Agregando..." : "Agregar a la empresa"}
              </button>
            </div>
          </form>
        </section>
      ) : null}

      {!cargando && empresa && !puedeGestionar ? (
        <p className="mt-6 rounded-xl border border-amber-200 bg-amber-50 p-4 text-sm text-amber-900">
          Solo los administradores de esta empresa pueden gestionar sus
          usuarios.
        </p>
      ) : null}

      {!cargando && empresa && puedeGestionar ? (
        <div className="mt-6 overflow-x-auto rounded-xl border bg-white">
          <table className="w-full min-w-[680px] text-left text-sm">
            <thead className="border-b bg-zinc-50">
              <tr>
                <th className="p-3">Usuario</th>
                <th className="p-3">Rol</th>
                <th className="p-3">Estado</th>
                <th className="p-3">Acciones</th>
              </tr>
            </thead>
            <tbody>
              {usuarios.map((usuario) => {
                const administrador = esAdministrador(usuario);
                return (
                  <tr key={usuario.id} className="border-b last:border-0">
                    <td className="p-3">
                      <p className="font-medium">{usuario.email}</p>
                      <p className="text-xs text-zinc-500">{usuario.nombre}</p>
                    </td>
                    <td className="p-3">
                      {administrador ? (
                        <span className="rounded-full border border-zinc-300 bg-zinc-100 px-2.5 py-0.5 text-xs font-medium text-zinc-700">
                          {ROL_ETIQUETA[usuario.rol] ?? usuario.rol}
                        </span>
                      ) : (
                        <select
                          value={usuario.rol}
                          disabled={procesando === usuario.id}
                          onChange={(event) =>
                            void cambiarRol(
                              usuario,
                              event.target.value as RolOperativo,
                            )
                          }
                          className="rounded-lg border border-zinc-300 px-2.5 py-1.5 text-sm text-zinc-950 disabled:opacity-60"
                        >
                          {ROLES_OPERATIVOS.map((rol) => (
                            <option key={rol.valor} value={rol.valor}>
                              {rol.etiqueta}
                            </option>
                          ))}
                        </select>
                      )}
                    </td>
                    <td className="p-3">
                      <span
                        className={`inline-flex rounded-full border px-2.5 py-0.5 text-xs font-semibold ${
                          usuario.activo
                            ? "border-emerald-200 bg-emerald-50 text-emerald-700"
                            : "border-amber-200 bg-amber-50 text-amber-800"
                        }`}
                      >
                        {usuario.activo ? "Activo" : "Inactivo"}
                      </span>
                    </td>
                    <td className="p-3">
                      {administrador ? (
                        <span className="text-xs text-zinc-500">
                          Solo superadmin
                        </span>
                      ) : (
                        <button
                          type="button"
                          disabled={procesando === usuario.id}
                          onClick={() => void quitarUsuario(usuario)}
                          className="rounded-lg border border-zinc-300 px-3 py-1.5 text-xs font-medium text-zinc-700 hover:bg-zinc-100 disabled:cursor-not-allowed disabled:opacity-60"
                        >
                          Quitar acceso
                        </button>
                      )}
                    </td>
                  </tr>
                );
              })}
              {usuarios.length === 0 ? (
                <tr>
                  <td className="p-4 text-zinc-600" colSpan={4}>
                    Esta empresa todavía no tiene usuarios con membresía.
                  </td>
                </tr>
              ) : null}
            </tbody>
          </table>
        </div>
      ) : null}
    </main>
  );
}
