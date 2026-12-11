"use client";

import type { FormEvent } from "react";
import { useCallback, useEffect, useState, useTransition } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";

import { BrandText } from "@/components/BrandText";
import { LogoutButton } from "@/components/LogoutButton";
import { apiErrorMessage, apiFetch } from "@/lib/api";
import { clearToken, getToken } from "@/lib/auth";

type Rol = "admin" | "especialista" | "revisor" | "cliente";

type Membresia = {
  empresa_id: string;
  razon_social: string;
  ruc: string;
  rol: string;
};

type Usuario = {
  id: string;
  email: string;
  nombre: string;
  activo: boolean;
  es_admin_ff: boolean;
  es_superadmin: boolean;
  membresias: Membresia[];
};

type Empresa = {
  id: string;
  ruc: string;
  razon_social: string;
};

type BorradorMembresia = {
  empresa_id: string;
  rol: Rol;
};

type BorradorUsuario = {
  email: string;
  nombre: string;
  activo: boolean;
  es_admin_ff: boolean;
  es_superadmin: boolean;
  membresias: BorradorMembresia[];
};

const ROLES: { valor: Rol; etiqueta: string }[] = [
  { valor: "admin", etiqueta: "Administrador" },
  { valor: "especialista", etiqueta: "Especialista" },
  { valor: "revisor", etiqueta: "Revisor" },
  { valor: "cliente", etiqueta: "Cliente" },
];

const ROL_ETIQUETA: Record<string, string> = Object.fromEntries(
  ROLES.map((rol) => [rol.valor, rol.etiqueta]),
);

function borradorVacio(): BorradorUsuario {
  return {
    email: "",
    nombre: "",
    activo: true,
    es_admin_ff: false,
    es_superadmin: false,
    membresias: [],
  };
}

function borradorDesdeUsuario(usuario: Usuario): BorradorUsuario {
  return {
    email: usuario.email,
    nombre: usuario.nombre,
    activo: usuario.activo,
    es_admin_ff: usuario.es_admin_ff,
    es_superadmin: usuario.es_superadmin,
    membresias: usuario.membresias.map((membresia) => ({
      empresa_id: membresia.empresa_id,
      rol: (ROLES.some((rol) => rol.valor === membresia.rol)
        ? membresia.rol
        : "cliente") as Rol,
    })),
  };
}

export default function SuperadminPage() {
  const router = useRouter();
  const [usuarios, setUsuarios] = useState<Usuario[]>([]);
  const [empresas, setEmpresas] = useState<Empresa[]>([]);
  const [cargando, setCargando] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [aviso, setAviso] = useState<string | null>(null);
  const [procesando, setProcesando] = useState<string | null>(null);
  const [formularioAbierto, setFormularioAbierto] = useState(false);
  const [editandoId, setEditandoId] = useState<string | null>(null);
  const [borrador, setBorrador] = useState<BorradorUsuario>(borradorVacio);
  const [errorFormulario, setErrorFormulario] = useState<string | null>(null);
  const [, startTransition] = useTransition();

  const cargar = useCallback(async () => {
    const token = getToken();
    if (!token) {
      router.replace("/login");
      return;
    }
    setError(null);
    try {
      const [respuestaUsuarios, respuestaEmpresas] = await Promise.all([
        apiFetch("/superadmin/usuarios", {
          headers: { Authorization: `Bearer ${token}` },
        }),
        apiFetch("/empresas", {
          headers: { Authorization: `Bearer ${token}` },
        }),
      ]);
      if (respuestaUsuarios.status === 401 || respuestaEmpresas.status === 401) {
        clearToken();
        router.replace("/login");
        return;
      }
      if (respuestaUsuarios.status === 403) {
        throw new Error("Solo un superadmin puede gestionar usuarios.");
      }
      if (!respuestaUsuarios.ok || !respuestaEmpresas.ok) {
        throw new Error("No se pudieron cargar los datos de gestión.");
      }
      const cuerpoUsuarios = (await respuestaUsuarios.json()) as Usuario[];
      const cuerpoEmpresas = (await respuestaEmpresas.json()) as Empresa[];
      setUsuarios(cuerpoUsuarios);
      setEmpresas(cuerpoEmpresas);
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : "No se pudieron cargar usuarios. Requiere rol superadmin.",
      );
    } finally {
      setCargando(false);
    }
  }, [router]);

  useEffect(() => {
    startTransition(() => {
      void cargar();
    });
  }, [cargar, startTransition]);

  function abrirCrear() {
    setEditandoId(null);
    setBorrador(borradorVacio());
    setErrorFormulario(null);
    setAviso(null);
    setFormularioAbierto(true);
  }

  function abrirEditar(usuario: Usuario) {
    setEditandoId(usuario.id);
    setBorrador(borradorDesdeUsuario(usuario));
    setErrorFormulario(null);
    setAviso(null);
    setFormularioAbierto(true);
  }

  function cerrarFormulario() {
    setFormularioAbierto(false);
    setEditandoId(null);
    setErrorFormulario(null);
  }

  function agregarMembresia() {
    if (empresas.length === 0) return;
    setBorrador((previo) => ({
      ...previo,
      membresias: [
        ...previo.membresias,
        { empresa_id: empresas[0].id, rol: "cliente" },
      ],
    }));
  }

  function actualizarEmpresaMembresia(indice: number, empresaId: string) {
    setBorrador((previo) => ({
      ...previo,
      membresias: previo.membresias.map((membresia, posicion) =>
        posicion === indice
          ? { ...membresia, empresa_id: empresaId }
          : membresia,
      ),
    }));
  }

  function actualizarRolMembresia(indice: number, rol: Rol) {
    setBorrador((previo) => ({
      ...previo,
      membresias: previo.membresias.map((membresia, posicion) =>
        posicion === indice ? { ...membresia, rol } : membresia,
      ),
    }));
  }

  function quitarMembresia(indice: number) {
    setBorrador((previo) => ({
      ...previo,
      membresias: previo.membresias.filter(
        (_membresia, posicion) => posicion !== indice,
      ),
    }));
  }

  async function guardar(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const token = getToken();
    if (!token) {
      router.replace("/login");
      return;
    }
    setProcesando("formulario");
    setErrorFormulario(null);
    setAviso(null);

    const payload = {
      email: borrador.email.trim(),
      nombre: borrador.nombre.trim(),
      activo: borrador.activo,
      es_admin_ff: borrador.es_admin_ff,
      es_superadmin: borrador.es_superadmin,
      membresias: borrador.membresias
        .filter((membresia) => membresia.empresa_id)
        .map((membresia) => ({
          empresa_id: membresia.empresa_id,
          rol: membresia.rol,
        })),
    };

    try {
      const response = await apiFetch(
        editandoId
          ? `/superadmin/usuarios/${editandoId}`
          : "/superadmin/usuarios",
        {
          method: editandoId ? "PATCH" : "POST",
          headers: {
            Authorization: `Bearer ${token}`,
            "Content-Type": "application/json",
          },
          body: JSON.stringify(payload),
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
            "No se pudo guardar el usuario. Revisa los datos.",
          ),
        );
      }
      setAviso(editandoId ? "Usuario actualizado." : "Usuario creado.");
      setFormularioAbierto(false);
      setEditandoId(null);
      await cargar();
    } catch (err) {
      setErrorFormulario(
        err instanceof Error ? err.message : "No se pudo guardar el usuario.",
      );
    } finally {
      setProcesando(null);
    }
  }

  async function cambiarActivo(usuario: Usuario) {
    const token = getToken();
    if (!token) {
      router.replace("/login");
      return;
    }
    if (usuario.activo) {
      const confirmado = window.confirm(
        `¿Desactivar la cuenta ${usuario.email}? No podrá iniciar sesión hasta reactivarla.`,
      );
      if (!confirmado) return;
    }
    setProcesando(usuario.id);
    setError(null);
    setAviso(null);
    try {
      const response = await apiFetch(`/superadmin/usuarios/${usuario.id}`, {
        method: "PATCH",
        headers: {
          Authorization: `Bearer ${token}`,
          "Content-Type": "application/json",
        },
        body: JSON.stringify({ activo: !usuario.activo }),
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
            "No se pudo cambiar el estado del usuario.",
          ),
        );
      }
      const actualizado = (await response.json()) as Usuario;
      setUsuarios((previos) =>
        previos.map((item) =>
          item.id === actualizado.id ? actualizado : item,
        ),
      );
      setAviso(
        actualizado.activo ? "Usuario reactivado." : "Usuario desactivado.",
      );
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : "No se pudo cambiar el estado del usuario.",
      );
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
            Gestiona cuentas, administradores y sus empresas. Las cuentas se
            crean sin contraseña: el acceso es solo con Auth0.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-3">
          <Link
            href="/empresas"
            className="rounded-lg border border-zinc-300 bg-white px-4 py-2 text-sm font-medium text-zinc-950 hover:bg-zinc-100"
          >
            Registrar empresa
          </Link>
          <LogoutButton />
        </div>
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

      <div className="mt-6 flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-lg font-semibold text-zinc-950">Usuarios</h2>
          <p className="text-sm text-zinc-600">
            {usuarios.length} cuenta(s). El superadmin puede crear y editar
            administradores; cada admin gestiona los roles operativos de sus
            empresas.
          </p>
        </div>
        <button
          type="button"
          onClick={abrirCrear}
          className="rounded-lg bg-zinc-950 px-4 py-2 text-sm font-medium text-white hover:bg-zinc-800"
        >
          Nuevo usuario
        </button>
      </div>

      {formularioAbierto ? (
        <section className="mt-5 rounded-2xl border border-zinc-200 bg-white p-5 shadow-sm">
          <h3 className="text-base font-semibold text-zinc-950">
            {editandoId ? "Editar usuario" : "Nuevo usuario"}
          </h3>
          <form className="mt-4 space-y-4" onSubmit={guardar}>
            <div className="grid gap-4 sm:grid-cols-2">
              <label className="space-y-1.5 text-sm font-medium text-zinc-800">
                Email
                <input
                  type="email"
                  required
                  autoComplete="email"
                  value={borrador.email}
                  onChange={(event) =>
                    setBorrador((previo) => ({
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
                  value={borrador.nombre}
                  onChange={(event) =>
                    setBorrador((previo) => ({
                      ...previo,
                      nombre: event.target.value,
                    }))
                  }
                  className="w-full rounded-lg border border-zinc-300 px-3 py-2 font-normal text-zinc-950 outline-none focus:border-zinc-950 focus:ring-2 focus:ring-zinc-950/10"
                />
              </label>
            </div>

            <div className="flex flex-wrap gap-5 text-sm text-zinc-800">
              <label className="flex items-center gap-2">
                <input
                  type="checkbox"
                  checked={borrador.activo}
                  onChange={(event) =>
                    setBorrador((previo) => ({
                      ...previo,
                      activo: event.target.checked,
                    }))
                  }
                />
                Cuenta activa
              </label>
              <label className="flex items-center gap-2">
                <input
                  type="checkbox"
                  checked={borrador.es_admin_ff}
                  onChange={(event) =>
                    setBorrador((previo) => ({
                      ...previo,
                      es_admin_ff: event.target.checked,
                    }))
                  }
                />
                Admin FF (ve todas las empresas)
              </label>
              <label className="flex items-center gap-2">
                <input
                  type="checkbox"
                  checked={borrador.es_superadmin}
                  onChange={(event) =>
                    setBorrador((previo) => ({
                      ...previo,
                      es_superadmin: event.target.checked,
                    }))
                  }
                />
                Superadmin
              </label>
            </div>

            <fieldset className="rounded-xl border border-zinc-200 p-4">
              <legend className="px-1 text-sm font-medium text-zinc-800">
                Empresas y roles
              </legend>
              {borrador.membresias.length === 0 ? (
                <p className="text-sm text-zinc-600">
                  Sin empresas asignadas. Para registrar un cliente, agrega una
                  empresa con rol Administrador.
                </p>
              ) : null}
              <div className="space-y-2">
                {borrador.membresias.map((membresia, indice) => (
                  <div
                    key={`${membresia.empresa_id}-${indice}`}
                    className="grid gap-2 sm:grid-cols-[1fr_180px_auto]"
                  >
                    <select
                      value={membresia.empresa_id}
                      onChange={(event) =>
                        actualizarEmpresaMembresia(
                          indice,
                          event.target.value,
                        )
                      }
                      className="rounded-lg border border-zinc-300 px-3 py-2 text-sm text-zinc-950"
                    >
                      <option value="">Selecciona una empresa</option>
                      {empresas.map((empresa) => (
                        <option key={empresa.id} value={empresa.id}>
                          {empresa.razon_social} · {empresa.ruc}
                        </option>
                      ))}
                    </select>
                    <select
                      value={membresia.rol}
                      onChange={(event) =>
                        actualizarRolMembresia(
                          indice,
                          event.target.value as Rol,
                        )
                      }
                      className="rounded-lg border border-zinc-300 px-3 py-2 text-sm text-zinc-950"
                    >
                      {ROLES.map((rol) => (
                        <option key={rol.valor} value={rol.valor}>
                          {rol.etiqueta}
                        </option>
                      ))}
                    </select>
                    <button
                      type="button"
                      onClick={() => quitarMembresia(indice)}
                      className="rounded-lg border border-zinc-300 px-3 py-2 text-sm text-zinc-700 hover:bg-zinc-100"
                    >
                      Quitar
                    </button>
                  </div>
                ))}
              </div>
              <button
                type="button"
                onClick={agregarMembresia}
                disabled={empresas.length === 0}
                className="mt-3 rounded-lg border border-zinc-300 px-3 py-2 text-sm font-medium text-zinc-950 hover:bg-zinc-100 disabled:cursor-not-allowed disabled:opacity-50"
              >
                Agregar empresa
              </button>
              {empresas.length === 0 ? (
                <p className="mt-2 text-xs text-zinc-500">
                  Todavía no hay empresas. Regístralas desde{" "}
                  <Link href="/empresas" className="underline">
                    Mis empresas
                  </Link>
                  .
                </p>
              ) : null}
            </fieldset>

            {errorFormulario ? (
              <p role="alert" className="text-sm text-red-600">
                {errorFormulario}
              </p>
            ) : null}

            <div className="flex flex-wrap gap-2">
              <button
                type="submit"
                disabled={procesando === "formulario"}
                className="rounded-lg bg-zinc-950 px-4 py-2 text-sm font-medium text-white hover:bg-zinc-800 disabled:cursor-not-allowed disabled:opacity-60"
              >
                {procesando === "formulario" ? "Guardando..." : "Guardar"}
              </button>
              <button
                type="button"
                onClick={cerrarFormulario}
                className="rounded-lg border border-zinc-300 px-4 py-2 text-sm font-medium text-zinc-700 hover:bg-zinc-100"
              >
                Cancelar
              </button>
            </div>
          </form>
        </section>
      ) : null}

      {cargando ? <p className="mt-6">Cargando...</p> : null}

      <div className="mt-6 overflow-x-auto rounded-xl border bg-white">
        <table className="w-full min-w-[820px] text-left text-sm">
          <thead className="border-b bg-zinc-50">
            <tr>
              <th className="p-3">Usuario</th>
              <th className="p-3">Empresas y roles</th>
              <th className="p-3">Estado</th>
              <th className="p-3">Acciones</th>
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
                  <div className="flex max-w-md flex-wrap gap-1.5">
                    {usuario.es_superadmin ? (
                      <span className="rounded-full bg-zinc-950 px-2 py-0.5 text-xs font-medium text-white">
                        Superadmin
                      </span>
                    ) : null}
                    {usuario.es_admin_ff ? (
                      <span className="rounded-full border border-zinc-300 bg-zinc-100 px-2 py-0.5 text-xs font-medium text-zinc-700">
                        Admin FF
                      </span>
                    ) : null}
                    {usuario.membresias.length === 0 &&
                    !usuario.es_admin_ff &&
                    !usuario.es_superadmin ? (
                      <span className="text-xs text-zinc-500">Sin empresas</span>
                    ) : null}
                    {usuario.membresias.map((membresia) => (
                      <span
                        key={membresia.empresa_id}
                        className="rounded-full border border-zinc-200 bg-white px-2 py-0.5 text-xs text-zinc-700"
                        title={`${membresia.razon_social} · RUC ${membresia.ruc}`}
                      >
                        {membresia.razon_social}:{" "}
                        {ROL_ETIQUETA[membresia.rol] ?? membresia.rol}
                      </span>
                    ))}
                  </div>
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
                  <div className="flex flex-wrap gap-2">
                    <button
                      type="button"
                      onClick={() => abrirEditar(usuario)}
                      className="rounded-lg border border-zinc-300 px-3 py-1.5 text-xs font-medium text-zinc-950 hover:bg-zinc-100"
                    >
                      Editar
                    </button>
                    <button
                      type="button"
                      disabled={procesando === usuario.id}
                      onClick={() => void cambiarActivo(usuario)}
                      className="rounded-lg border border-zinc-300 px-3 py-1.5 text-xs font-medium text-zinc-700 hover:bg-zinc-100 disabled:cursor-not-allowed disabled:opacity-60"
                    >
                      {usuario.activo ? "Desactivar" : "Activar"}
                    </button>
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </main>
  );
}
